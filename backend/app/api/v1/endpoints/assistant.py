"""ИИ-ассистент платформы: диалоги, ответы со стримингом (SSE), фоновые сводки, выгрузки.

Доступ — право assistant:view и флаг AI_ASSISTANT_ENABLED. Объём данных в
ответах — права самого пользователя (см. services/assistant/registry.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal, get_db
from app.core.deps import CurrentUser
from app.core.permissions import Action, require_access
from app.models.assistant import (
    AssistantAttachment, AssistantExport, AssistantJob, AssistantMessage, AssistantThread,
)
from app.models.user import User
from app.services.assistant import budget
from app.services.assistant.context import ContextItem
from app.services.assistant.registry import ToolError, available_tools, export_allowed, user_grants

router = APIRouter(prefix="/assistant", tags=["assistant"])
logger = logging.getLogger(__name__)

DB = Annotated[AsyncSession, Depends(get_db)]

EXAMPLES = [
    "Сколько у нас учеников поступления 2027 года по странам?",
    "Что последним написал ученик Айгерим?",
    "Сделай сводку по Telegram-чатам за неделю",
    "Покажи конспект последней встречи с Данияром",
    "У кого из менторов больше всего просроченных задач?",
    "Как в платформе назначить ментора?",
]


def _guard(user: User) -> None:
    if not settings.AI_ASSISTANT_ENABLED:
        raise HTTPException(status_code=404, detail="Ассистент выключен")
    require_access(user, "assistant", Action.view)


async def _own_thread(db: AsyncSession, user: User, thread_id: uuid.UUID) -> AssistantThread:
    thread = await db.get(AssistantThread, thread_id)
    if not thread or thread.user_id != user.id:
        raise HTTPException(status_code=404, detail="Диалог не найден")
    return thread


@router.get("/status")
async def status(current_user: CurrentUser):
    require_access(current_user, "assistant", Action.view)
    tools = available_tools(current_user) if settings.AI_ASSISTANT_ENABLED else []
    return {
        "enabled": settings.AI_ASSISTANT_ENABLED,
        "can_export": export_allowed(current_user),
        "telegram_content": settings.AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED,
        "actions_enabled": settings.AI_ASSISTANT_ACTIONS_ENABLED,
        "can_review": f"assistant:{Action.manage.value}" in user_grants(current_user),
        "tools": [t.name for t in tools],
        "examples": EXAMPLES,
    }


def _thread_out(t: AssistantThread) -> dict:
    return {"id": str(t.id), "title": t.title, "channel": t.channel,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "updated_at": t.updated_at.isoformat() if t.updated_at else None}


@router.get("/threads")
async def list_threads(db: DB, current_user: CurrentUser):
    _guard(current_user)
    threads = (await db.execute(
        select(AssistantThread).where(AssistantThread.user_id == current_user.id)
        .order_by(AssistantThread.updated_at.desc()).limit(100)
    )).scalars().all()
    return [_thread_out(t) for t in threads]


@router.post("/threads")
async def create_thread(db: DB, current_user: CurrentUser):
    _guard(current_user)
    now = datetime.now(timezone.utc)
    thread = AssistantThread(id=uuid.uuid4(), user_id=current_user.id, channel="web", created_at=now, updated_at=now)
    db.add(thread)
    await db.commit()
    return _thread_out(thread)


def _tool_out(m: AssistantMessage) -> dict:
    meta = m.tool_result_meta or {}
    # SQL в браузер не отдаём: «Как посчитано» — простыми словами (explain), запрос остаётся в аудите.
    args = {k: v for k, v in (m.tool_args or {}).items() if k != "sql"}
    return {"id": str(m.id), "tool": m.tool_name, "label": m.content, "args": args,
            # Выгрузка — только для списков и таблиц: одно число в Excel не нужно.
            "exportable": bool(m.sql_text) and (meta.get("total_rows") or 0) > 1, "total_rows": meta.get("total_rows"), "shown_rows": meta.get("shown_rows"),
            "truncated": bool(meta.get("truncated")), "error": meta.get("error"), "note": meta.get("note"),
            "explain": meta.get("explain")}


@router.get("/threads/{thread_id}")
async def get_thread(thread_id: uuid.UUID, db: DB, current_user: CurrentUser):
    _guard(current_user)
    thread = await _own_thread(db, current_user, thread_id)
    msgs = list((await db.execute(
        select(AssistantMessage).where(AssistantMessage.thread_id == thread.id).order_by(AssistantMessage.created_at)
    )).scalars().all())
    tools = {str(m.id): m for m in msgs if m.role == "tool"}
    from app.services.assistant.attachments import attachment_out

    files: dict = {}
    for a in (await db.execute(select(AssistantAttachment).where(AssistantAttachment.thread_id == thread.id)
                               .order_by(AssistantAttachment.created_at))).scalars().all():
        files.setdefault(a.message_id, []).append(attachment_out(a))
    out = []
    for m in msgs:
        if m.role == "tool":
            continue
        item = {"id": str(m.id), "role": m.role, "content": m.content,
                "created_at": m.created_at.isoformat() if m.created_at else None}
        if m.role == "user":
            item["attachments"] = files.get(m.id, [])
            item["context"] = (m.tool_result_meta or {}).get("context") or []
        if m.role == "assistant":
            item["sources"] = [_tool_out(tools[s]) for s in (m.sources or []) if s in tools]
            meta = m.tool_result_meta or {}
            item["truncated"] = bool(meta.get("truncated"))
            item["error"] = bool(meta.get("error"))
            item["feedback"] = m.feedback
            for key in ("mode", "topic", "cascade"):
                if key in meta:
                    item[key] = meta[key]
        out.append(item)
    jobs = (await db.execute(
        select(AssistantJob).where(AssistantJob.thread_id == thread.id).order_by(AssistantJob.created_at)
    )).scalars().all()
    return {**_thread_out(thread), "messages": out, "jobs": [_job_out(j) for j in jobs]}


@router.delete("/threads/{thread_id}")
async def delete_thread(thread_id: uuid.UUID, db: DB, current_user: CurrentUser):
    _guard(current_user)
    thread = await _own_thread(db, current_user, thread_id)
    from app.services.assistant.attachments import delete_files_of_thread

    await delete_files_of_thread(db, thread.id)
    await db.execute(delete(AssistantThread).where(AssistantThread.id == thread.id))
    await db.commit()
    return {"ok": True}


class AskBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    attachment_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    context: list[ContextItem] = Field(default_factory=list, max_length=6)


def _sse(event: dict) -> bytes:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8")


@router.post("/threads/{thread_id}/messages")
async def ask(thread_id: uuid.UUID, body: AskBody, db: DB, current_user: CurrentUser):
    """Вопрос ассистенту. Ответ — поток SSE: tool, tool_done, delta, progress, job, export, done, error."""
    _guard(current_user)
    await _own_thread(db, current_user, thread_id)
    if body.attachment_ids:
        found = (await db.execute(select(AssistantAttachment).where(
            AssistantAttachment.id.in_(body.attachment_ids)))).scalars().all()
        if len(found) != len(set(body.attachment_ids)) or any(
                a.user_id != current_user.id or a.message_id is not None for a in found):
            raise HTTPException(status_code=400, detail="Вложение не найдено — загрузите файл ещё раз")
    if body.context:
        from app.services.assistant import context as ctx_service
        from app.services.assistant.scope import scope_student_ids

        try:
            await ctx_service.resolve(db, current_user, await scope_student_ids(db, current_user), body.context)
        except ToolError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        await budget.check_before_request(db, current_user)
    except budget.LimitExceeded as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    user_id = current_user.id
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event: dict) -> None:
        await queue.put(event)

    async def worker() -> None:
        from app.services.assistant.service import run_turn

        async with AsyncSessionLocal() as session:
            try:
                user = await session.get(User, user_id)
                thread = await session.get(AssistantThread, thread_id)
                await run_turn(session, user, thread, body.text.strip(), emit, attachment_ids=body.attachment_ids,
                               context=body.context)
            except Exception as e:  # ошибка хода не должна оборвать поток молча
                logger.exception("assistant turn failed")
                await session.rollback()
                error_text = _error_text(e)
                await _save_error(session, thread_id, error_text)
                await emit({"type": "error", "text": error_text})
            finally:
                await queue.put(None)

    async def stream():
        task = asyncio.create_task(worker())
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield _sse(event)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def _save_error(session: AsyncSession, thread_id: uuid.UUID, error_text: str) -> None:
    """Ошибка остаётся в диалоге рядом с вопросом (вопрос закоммичен в начале хода)."""
    try:
        session.add(AssistantMessage(id=uuid.uuid4(), thread_id=thread_id, role="assistant", content=error_text,
                                     model_content=None, tool_result_meta={"error": True}))
        await session.commit()
    except Exception:  # pragma: no cover - не мешаем отдать ошибку пользователю
        logger.exception("assistant: не удалось сохранить ошибку хода")
        await session.rollback()


def _error_text(e: Exception) -> str:
    from app.services.assistant.llm import LlmError

    if isinstance(e, LlmError):
        return f"Модель недоступна: {e}"
    try:
        import openai
    except ImportError:  # pragma: no cover
        openai = None
    if openai is not None and isinstance(e, openai.APIError):
        text = str(e).lower()
        if "credit" in text or "quota" in text or "billing" in text:
            return "Закончился баланс OpenAI — ассистент не может ответить. Сообщите администратору."
        if isinstance(e, (openai.AuthenticationError, openai.PermissionDeniedError)):
            return "Ключ OpenAI не подходит. Сообщите администратору."
        return "Сервис ИИ сейчас недоступен. Попробуйте позже."
    return "Не удалось получить ответ. Попробуйте ещё раз."


class FeedbackBody(BaseModel):
    good: bool
    comment: str | None = Field(None, max_length=1000)


_LABEL = re.compile(r"\b[SUPN]\d+\b")


@router.post("/messages/{message_id}/feedback")
async def feedback(message_id: uuid.UUID, body: FeedbackBody, db: DB, current_user: CurrentUser):
    """👍/👎 под ответом. 👍 на простой ответ с одним вызовом — кандидат в библиотеку примеров (не одобрен)."""
    _guard(current_user)
    msg = await db.get(AssistantMessage, message_id)
    thread = await db.get(AssistantThread, msg.thread_id) if msg else None
    if not msg or not thread or thread.user_id != current_user.id or msg.role != "assistant":
        raise HTTPException(status_code=404, detail="Ответ не найден")
    msg.feedback = {"good": body.good, "comment": body.comment, "at": datetime.now(timezone.utc).isoformat()}
    candidate = False
    meta = msg.tool_result_meta or {}
    if body.good and meta.get("mode") == "small" and len(msg.sources or []) == 1:
        tool_msg = await db.get(AssistantMessage, uuid.UUID(msg.sources[0]))
        question = (await db.execute(
            select(AssistantMessage.model_content).where(
                AssistantMessage.thread_id == thread.id, AssistantMessage.role == "user",
                AssistantMessage.created_at <= msg.created_at,
            ).order_by(AssistantMessage.created_at.desc()).limit(1)
        )).scalar()
        if tool_msg and question and not (tool_msg.tool_result_meta or {}).get("error"):
            args = tool_msg.tool_args or {}
            # Метки в аргументах должны быть из самого вопроса, иначе пример бессмыслен.
            if set(_LABEL.findall(json.dumps(args, ensure_ascii=False))) <= set(_LABEL.findall(question)):
                from app.services.assistant import examples

                candidate = await examples.add_feedback_candidate(
                    db, question=question, topic=meta.get("topic") or "complex",
                    call={"tool": tool_msg.tool_name, "args": args}, message_id=msg.id)
    correction = False
    if not body.good and body.comment:
        # «Как правильно» — в очередь поправок: после проверки руководителем станет памятью ассистента.
        from app.services.assistant import memory

        correction = await memory.propose(db, current_user, msg, body.comment) is not None
    await db.commit()
    return {"ok": True, "candidate": candidate, "correction": correction}


class MemoryReview(BaseModel):
    approve: bool
    text: str | None = Field(None, max_length=2000)
    scope: Literal["global", "user"] | None = None


def _memory_out(m) -> dict:
    return {"id": str(m.id), "text": m.text, "question": m.question, "answer": (m.answer or "")[:1500],
            "status": m.status, "scope": m.scope, "created_at": m.created_at, "reviewed_at": m.reviewed_at,
            "people": len(m.entity_refs or [])}


@router.get("/memory")
async def memory_list(db: DB, current_user: CurrentUser, status: Literal["proposed", "approved", "rejected"] = "proposed"):
    """Очередь поправок «как правильно» (и уже принятые) — для админа и академ-хеда."""
    _guard(current_user)
    require_access(current_user, "assistant", Action.manage)
    from app.models.assistant import AssistantMemory

    items = (await db.execute(select(AssistantMemory).where(AssistantMemory.status == status)
                              .order_by(AssistantMemory.created_at.desc()).limit(200))).scalars().all()
    return {"items": [_memory_out(m) for m in items]}


@router.post("/memory/{memory_id}/review")
async def memory_review(memory_id: uuid.UUID, body: MemoryReview, db: DB, current_user: CurrentUser):
    _guard(current_user)
    require_access(current_user, "assistant", Action.manage)
    from app.services.assistant import memory

    mem = await memory.review(db, current_user, memory_id, approve=body.approve, text=body.text, scope=body.scope)
    if not mem:
        raise HTTPException(status_code=404, detail="Поправка не найдена")
    await db.commit()
    return _memory_out(mem)


@router.get("/context/search")
async def context_search(db: DB, current_user: CurrentUser, q: str = ""):
    """«Прикрепить из платформы»: свои ученики и сотрудники."""
    _guard(current_user)
    from app.services.assistant import context as ctx_service
    from app.services.assistant.scope import scope_student_ids

    return await ctx_service.search(db, await scope_student_ids(db, current_user), q[:100])


@router.get("/context/students/{student_id}")
async def context_student(student_id: uuid.UUID, db: DB, current_user: CurrentUser):
    """Карточка ученика для контекста «спросить про эту страницу». Чужой ученик — 404."""
    _guard(current_user)
    from app.services.assistant import context as ctx_service
    from app.services.assistant.scope import scope_student_ids

    card = await ctx_service.student_card(db, await scope_student_ids(db, current_user), student_id)
    if not card:
        raise HTTPException(status_code=404, detail="Ученик не найден")
    return card


@router.post("/attachments")
async def upload_attachment(db: DB, current_user: CurrentUser, file: UploadFile = File(...)):
    """Загрузить фото или документ к будущему вопросу. Привязка — при отправке вопроса."""
    _guard(current_user)
    from app.services.assistant import attachments

    content = await file.read(attachments.MAX_DOCUMENT_BYTES + 1)
    try:
        att = await attachments.save_upload(db, current_user, content=content, file_name=file.filename or "file",
                                            declared_mime=file.content_type)
    except ToolError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return attachments.attachment_out(att)


@router.get("/attachments/{attachment_id}")
async def download_attachment(attachment_id: uuid.UUID, db: DB, current_user: CurrentUser):
    """Файл вложения — только автору (превью фото, галерея, скачивание)."""
    _guard(current_user)
    att = await db.get(AssistantAttachment, attachment_id)
    if not att or att.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    from urllib.parse import quote

    from app.services.minio_service import minio_download

    content = await minio_download(att.storage_path)
    disposition = "inline" if att.kind == "image" else "attachment"
    return StreamingResponse(iter([content]), media_type=att.mime_type, headers={
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(att.file_name)}",
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    })


def _job_out(j: AssistantJob) -> dict:
    return {"id": str(j.id), "kind": j.kind, "status": j.status, "done": j.progress_done,
            "total": j.progress_total, "result": j.result_text, "error": j.error,
            "created_at": j.created_at.isoformat() if j.created_at else None}


@router.get("/jobs/{job_id}")
async def get_job(job_id: uuid.UUID, db: DB, current_user: CurrentUser):
    _guard(current_user)
    job = await db.get(AssistantJob, job_id)
    if not job or job.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    return _job_out(job)


class ExportBody(BaseModel):
    tool_message_id: uuid.UUID
    format: Literal["xlsx", "csv"] = "xlsx"
    title: str | None = None


@router.post("/exports")
async def create_export(body: ExportBody, db: DB, current_user: CurrentUser):
    """Кнопка «Выгрузить» под таблицей: тот же SQL, что дал ответ, без лимита 500 строк."""
    _guard(current_user)
    if not export_allowed(current_user):
        raise HTTPException(status_code=403, detail="Выгрузка недоступна для вашей роли")
    msg = await db.get(AssistantMessage, body.tool_message_id)
    thread = await db.get(AssistantThread, msg.thread_id) if msg else None
    if not msg or not thread or thread.user_id != current_user.id or msg.role != "tool" or not msg.sql_text:
        raise HTTPException(status_code=404, detail="Нечего выгружать")
    from app.services.assistant import export

    try:
        item = await export.create_export(
            db, current_user, sql=msg.sql_text, title=body.title or thread.title, fmt=body.format,
            thread_id=thread.id, source_message_id=msg.id, all_rows=True,
        )
    except ToolError as e:
        code = 429 if "Лимит" in str(e) else 400
        raise HTTPException(status_code=code, detail=str(e)) from e
    await db.commit()
    return {"id": str(item.id), "file_name": item.file_name, "rows": item.row_count, "note": item.error}


@router.get("/exports/{export_id}")
async def download_export(export_id: uuid.UUID, db: DB, current_user: CurrentUser):
    """Файл выгрузки — только автору и только пока не истёк срок."""
    _guard(current_user)
    item = await db.get(AssistantExport, export_id)
    if not item or item.user_id != current_user.id or item.status != "ready" or not item.storage_path:
        raise HTTPException(status_code=404, detail="Файл не найден или срок хранения истёк")
    if item.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=404, detail="Срок хранения файла истёк")
    from urllib.parse import quote

    from app.services.minio_service import minio_download

    content = await minio_download(item.storage_path)
    mime = ("text/csv; charset=utf-8" if item.file_format == "csv"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return StreamingResponse(
        iter([content]), media_type=mime,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(item.file_name)}"},
    )
