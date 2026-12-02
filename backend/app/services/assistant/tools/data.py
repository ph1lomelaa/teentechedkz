"""Универсальный доступ: run_sql, describe_table, export_to_excel, read_attachment."""
from __future__ import annotations

import io
import re
import uuid
import zipfile
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.permissions import Action
from app.models.document import Document
from app.models.service_act import ServiceAct
from app.models.telegram_attachment import TelegramAttachment
from app.models.telegram_chat_session import TelegramChatSession
from app.models.telegram_message import TelegramMessage
from app.models.user import UserRole
from app.services.assistant import sql_tool
from app.services.assistant.registry import (
    ToolContext, ToolError, ToolResult, export_allowed, sql_enabled, telegram_content_enabled, tool,
)
from app.services.assistant.scope import in_scope
from app.services.assistant.tools.common import clip
from app.services.assistant.views import VIEWS

_STUDENT_NAME_COLS = {"full_name", "student_name", "student"}
_STAFF_NAME_COLS = {"mentor_name", "staff_name", "manager_name", "assignee_name"}


def pseudonymize_rows(ctx: ToolContext, rows: list[dict], view_hint: set[str]) -> list[dict]:
    out = []
    for r in rows:
        new = {}
        sid = r.get("student_id") or (r.get("id") if "students" in view_hint else None)
        for key, value in r.items():
            if isinstance(value, str) and key in _STUDENT_NAME_COLS:
                new[key] = ctx.pseudo.student(sid, value) if sid else ctx.pseudo.label_for("student", value)
            elif isinstance(value, str) and key == "name" and "staff" in view_hint and r.get("id"):
                new[key] = ctx.pseudo.staff(r.get("id"), value)
            elif isinstance(value, str) and key in _STAFF_NAME_COLS:
                new[key] = ctx.pseudo.label_for("staff", value)
            elif isinstance(value, str) and key == "sender_name":
                new[key] = ctx.pseudo.person(value)
            else:
                new[key] = ctx.pseudo.scrub_value(value)
        out.append(new)
    return out


class RunSqlParams(BaseModel):
    sql: str = Field(description="Один SELECT (PostgreSQL) по views схемы assistant")
    purpose: str = Field(description="Коротко: что считаем — покажется пользователю в «Как посчитано»")


@tool("run_sql",
      "Универсальный SELECT по views схемы assistant (список и колонки — в справочнике платформы; детали — "
      "describe_table). Для любых чисел считай в SQL: COUNT/SUM/AVG/GROUP BY — никогда не считай по строкам "
      "результата, их отдаётся не больше 500. Перечисления в колонках — строки (pipeline_status = 'active_work'). "
      "Имена учеников в результате заменены метками; в WHERE по имени используй ILIKE с текстом из вопроса.",
      RunSqlParams, available=sql_enabled, source="sql", status_text="Считаю по базе…")
async def run_sql(ctx: ToolContext, p: RunSqlParams) -> ToolResult:
    sql = ctx.pseudo.restore(p.sql)
    # View, пустые для роли по правам (финансы, аудит…), — сразу «нет доступа», иначе модель скажет «0».
    from app.services.assistant.service import visible_views

    hidden = sorted(v.name for v in VIEWS if re.search(rf"\b{v.name}\b", sql) and v.name not in
                    visible_views(ctx.grants, ctx.user))
    if hidden:
        raise ToolError(f"У роли пользователя нет доступа к данным: {', '.join(hidden)}. Скажи об этом прямо, "
                        "не называй это нулём.")
    columns, rows, total, truncated, checked = await sql_tool.execute(
        sql, user=ctx.user, grants=ctx.grants, scope=ctx.scope, max_rows=sql_tool.MAX_ROWS,
    )
    hint = {v.name for v in VIEWS if re.search(rf"\b{v.name}\b", checked)}
    shown = rows[:200]
    note = None
    if len(rows) > len(shown):
        truncated = True
        note = f"Модели показаны первые {len(shown)} строк; для полного списка предложи выгрузку."
    return ToolResult(rows=pseudonymize_rows(ctx, shown, hint), total_rows=total, truncated=truncated,
                      note=note, sql=checked, extra={"columns": columns})


class DescribeParams(BaseModel):
    view: str = Field(description="Имя view схемы assistant, например students")


@tool("describe_table", "Колонки и описание view схемы assistant плюс 3 строки для примера.",
      DescribeParams, available=sql_enabled, source="schema", status_text="Смотрю структуру данных…")
async def describe_table(ctx: ToolContext, p: DescribeParams) -> ToolResult:
    from app.services.assistant.platform_map import view_columns

    view = next((v for v in VIEWS if v.name == p.view.strip().lower()), None)
    if not view:
        raise ToolError(f"Нет такого view. Доступны: {', '.join(v.name for v in VIEWS)}")
    cols = view_columns(view)
    columns, rows, total, _, _ = await sql_tool.execute(
        f"SELECT * FROM {view.name} LIMIT 3", user=ctx.user, grants=ctx.grants, scope=ctx.scope,
        max_rows=3, count_total=False,
    )
    sample = pseudonymize_rows(ctx, [{k: clip(str(v), 120) if v is not None else None for k, v in r.items()}
                                     for r in rows], {view.name})
    return ToolResult(rows=sample, total_rows=len(sample), truncated=False,
                      extra={"view": view.name, "description": view.description, "columns": cols})


class ExportParams(BaseModel):
    sql: str = Field(description="SELECT по views схемы assistant — те же данные, что пользователь хочет в файле")
    title: str = Field(description="Название файла по-русски, например «Ученики 2027»")
    format: Literal["xlsx", "csv"] = "xlsx"


@tool("export_to_excel",
      "Выгрузить результат запроса в Excel/CSV (до 50 000 строк). Ссылка на скачивание появится у пользователя. "
      "Вызывай, только когда пользователь просит файл или выгрузку.",
      ExportParams, kind="export", available=export_allowed, source="export", status_text="Готовлю файл…")
async def export_to_excel(ctx: ToolContext, p: ExportParams) -> ToolResult:
    from app.services.assistant import export

    item = await export.create_export(ctx.db, ctx.user, sql=ctx.pseudo.restore(p.sql), title=ctx.pseudo.restore(p.title),
                                      fmt=p.format, thread_id=ctx.thread_id)
    await ctx.emit({"type": "export", "export_id": str(item.id), "file_name": item.file_name,
                    "rows": item.row_count})
    return ToolResult(rows=[], total_rows=item.row_count, truncated=bool(item.error),
                      note=item.error, sql=item.sql_text,
                      extra={"export_ready": True, "rows_in_file": item.row_count,
                             "message": "Файл готов, ссылка показана пользователю под ответом."})


class AttachmentParams(BaseModel):
    kind: Literal["document", "telegram_attachment", "service_act"]
    id: str
    max_chars: int = 15000


def _extract_text(data: bytes, mime: str | None, name: str | None) -> str:
    name = (name or "").lower()
    mime = (mime or "").lower()
    if "pdf" in mime or name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:60])
    if name.endswith(".docx") or "wordprocessingml" in mime:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    if name.endswith(".xlsx") or "spreadsheetml" in mime:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        lines = []
        for ws in wb.worksheets[:5]:
            lines.append(f"# {ws.title}")
            for r in ws.iter_rows(max_row=300, values_only=True):
                lines.append("\t".join("" if v is None else str(v) for v in r))
        return "\n".join(lines)
    if mime.startswith("text/") or name.endswith((".txt", ".csv", ".md")):
        return data.decode("utf-8", "ignore")
    raise ToolError("Текст из такого файла не извлекается (поддерживаются PDF, DOCX, XLSX, TXT)")


@tool("read_attachment",
      "Прочитать текст файла платформы: документ ученика, вложение из Telegram или акт. Сканы без текстового слоя "
      "не читаются.",
      AttachmentParams, source="attachment", status_text="Читаю файл…")
async def read_attachment(ctx: ToolContext, p: AttachmentParams) -> ToolResult:
    from app.services.minio_service import minio_download

    try:
        ref = uuid.UUID(p.id)
    except ValueError as e:
        raise ToolError("Неверный id файла") from e
    text_value: str | None = None
    name = mime = storage = None
    if p.kind == "document":
        if not ctx.can("documents", Action.view):
            raise ToolError("Нет прав на документы")
        doc = await ctx.db.get(Document, ref)
        if not doc or not in_scope(ctx.scope, doc.student_id) or doc.doc_type.value == "id_scan":
            raise ToolError("Документ не найден или недоступен")
        name, mime, storage = doc.display_name or doc.file_name, doc.mime_type, doc.storage_path
    elif p.kind == "telegram_attachment":
        if not ctx.can("telegram_chats", Action.view) or not telegram_content_enabled(ctx.user):
            raise ToolError("Нет доступа к вложениям Telegram")
        att = await ctx.db.get(TelegramAttachment, ref)
        if not att:
            raise ToolError("Вложение не найдено")
        msg = await ctx.db.get(TelegramMessage, att.message_id)
        session = await ctx.db.get(TelegramChatSession, msg.session_id) if msg and msg.session_id else None
        student_id = session.student_id if session else None
        if student_id is None and ctx.user.role not in (UserRole.admin, UserRole.academic_head):
            raise ToolError("Вложение недоступно")
        if student_id is not None and not in_scope(ctx.scope, student_id):
            raise ToolError("Вложение недоступно")
        name, mime, storage = att.file_name, att.mime_type, att.storage_path
        text_value = att.parsed_text
    else:
        if not ctx.can("finance_desk", Action.view):
            raise ToolError("Акты доступны только финансовому доступу")
        act = await ctx.db.get(ServiceAct, ref)
        if not act or not in_scope(ctx.scope, act.student_id):
            raise ToolError("Акт не найден")
        name, mime, storage = act.file_name, "application/pdf", act.storage_path
    if not text_value:
        if not storage:
            raise ToolError("Файл не сохранён в хранилище")
        text_value = _extract_text(await minio_download(storage), mime, name)
    text_value = re.sub(r"\n{3,}", "\n\n", text_value or "").strip()
    if not text_value:
        return ToolResult(rows=[], total_rows=0, truncated=False,
                          note="Текста нет — вероятно, скан без текстового слоя (OCR пока не поддерживается).")
    limit = max(1000, min(p.max_chars, 15000))
    body = ctx.pseudo.scrub(text_value[:limit])
    return ToolResult(rows=[{"file": name, "text": body}], total_rows=len(text_value),
                      truncated=len(text_value) > limit,
                      note=(f"Показано {limit} из {len(text_value)} символов." if len(text_value) > limit else None),
                      sources=[{"type": p.kind, "id": str(ref)}])
