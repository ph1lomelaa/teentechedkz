"""Выгрузка результата запроса в xlsx/csv.

Файл получает человек, не модель, — поэтому без псевдонимов. Доступ: роли из
AI_ASSISTANT_EXPORT_ROLES; финансовые views сами вернут пусто без
finance_desk:view. Файл отдаётся только через GET /assistant/exports/{id}
автору выгрузки (без presigned-ссылок), живёт AI_ASSISTANT_EXPORT_TTL_MINUTES
и удаляется задачей cleanup_assistant_exports; запись остаётся в аудите.
"""
from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.assistant import AssistantExport, AssistantUsage
from app.models.user import User
from app.services.assistant import sql_tool
from app.services.assistant.registry import ToolError, export_allowed, user_grants
from app.services.assistant.scope import scope_student_ids

_SAFE = re.compile(r"[^\w\-]+", re.UNICODE)


def _today_utc():
    return datetime.now(timezone.utc).date()


async def exports_today(db: AsyncSession, user: User) -> int:
    usage = (await db.execute(
        select(AssistantUsage.exports).where(AssistantUsage.user_id == user.id, AssistantUsage.day == _today_utc())
    )).scalar()
    return int(usage or 0)


async def _bump_exports(db: AsyncSession, user: User) -> None:
    from sqlalchemy.dialects.postgresql import insert

    stmt = insert(AssistantUsage).values(id=uuid.uuid4(), user_id=user.id, day=_today_utc(), exports=1)
    stmt = stmt.on_conflict_do_update(constraint="uq_assistant_usage_user_day",
                                      set_={"exports": AssistantUsage.exports + 1})
    await db.execute(stmt)


def build_file(columns: list[str], rows: list[dict], fmt: str) -> bytes:
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(columns)
        for r in rows:
            writer.writerow(["" if r.get(c) is None else r.get(c) for c in columns])
        return ("﻿" + buf.getvalue()).encode("utf-8")
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Выгрузка")
    ws.append(columns)
    for r in rows:
        ws.append([_cell(r.get(c)) for c in columns])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _cell(value):
    if isinstance(value, (list, dict)):
        return str(value)
    return value


async def create_export(
    db: AsyncSession, user: User, *, sql: str, title: str, fmt: str = "xlsx",
    thread_id: uuid.UUID | None = None, source_message_id: uuid.UUID | None = None,
    all_rows: bool = False,
) -> AssistantExport:
    """all_rows=True (кнопка «Выгрузить»): LIMIT из ответа снимается — в файл идут все строки запроса."""
    if not export_allowed(user):
        raise ToolError("Выгрузка доступна только ролям из настройки AI_ASSISTANT_EXPORT_ROLES")
    if fmt not in ("xlsx", "csv"):
        raise ToolError("Формат: xlsx или csv")
    if await exports_today(db, user) >= settings.AI_ASSISTANT_EXPORTS_PER_DAY:
        raise ToolError(f"Лимит выгрузок на сегодня исчерпан ({settings.AI_ASSISTANT_EXPORTS_PER_DAY})")
    grants = user_grants(user)
    scope = await scope_student_ids(db, user)
    if all_rows:
        sql = sql_tool.strip_limit(sql_tool.validate_sql(sql))
    columns, rows, total, truncated, checked = await sql_tool.execute(
        sql, user=user, grants=grants, scope=scope, max_rows=settings.AI_ASSISTANT_EXPORT_MAX_ROWS,
    )
    content = build_file(columns, rows, fmt)
    base = _SAFE.sub("_", title or "vygruzka").strip("_")[:60] or "vygruzka"
    file_name = f"{base}_{datetime.now(timezone.utc):%Y%m%d_%H%M}.{fmt}"
    export_id = uuid.uuid4()
    storage_path = f"assistant-exports/{user.id}/{export_id}.{fmt}"
    from app.services.minio_service import get_minio

    mime = ("text/csv" if fmt == "csv"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    get_minio().put_object(bucket_name=settings.MINIO_BUCKET_NAME, object_name=storage_path,
                           data=BytesIO(content), length=len(content), content_type=mime)
    export = AssistantExport(
        id=export_id, user_id=user.id, thread_id=thread_id, source_message_id=source_message_id,
        sql_text=checked, file_format=fmt, file_name=file_name, storage_path=storage_path,
        row_count=len(rows), status="ready",
        error=(f"Показаны первые {len(rows)} из {total} строк" if truncated else None),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=settings.AI_ASSISTANT_EXPORT_TTL_MINUTES),
    )
    db.add(export)
    await _bump_exports(db, user)
    await db.flush()
    return export


async def cleanup_expired(db: AsyncSession) -> int:
    """Удалить файлы просроченных выгрузок из MinIO; запись остаётся (status=deleted)."""
    from app.services.minio_service import minio_delete

    now = datetime.now(timezone.utc)
    items = list((await db.execute(
        select(AssistantExport).where(AssistantExport.status == "ready", AssistantExport.expires_at < now)
    )).scalars().all())
    for e in items:
        if e.storage_path:
            try:
                await minio_delete(e.storage_path)
            except Exception:  # файла уже нет — всё равно помечаем
                pass
        e.status = "deleted"
        e.deleted_at = now
        e.storage_path = None
    return len(items)

