"""Сводки по Telegram-чатам: map-reduce на сервере.

Сырые сообщения не попадают в контекст агента: каждый чат сжимается отдельным
вызовом дешёвой модели (map, с кешем assistant_digests), затем сводки
объединяются (reduce). Агент получает только готовые сводки. Большие периоды
(> BACKGROUND_CHATS чатов или > BACKGROUND_MESSAGES сообщений) уходят в
arq-задачу assistant_digest_task, пользователь видит прогресс.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.assistant import AssistantDigest, AssistantJob
from app.models.student import Student
from app.models.telegram_chat_session import TelegramChatSession
from app.models.telegram_message import TelegramMessage
from app.models.user import User, UserRole
from app.services.assistant import llm, prompts
from app.services.assistant.pseudonym import Pseudonymizer
from app.services.assistant.registry import ToolContext, ToolResult
from app.services.assistant.wrap import wrap_text_block

BACKGROUND_CHATS = 10
BACKGROUND_MESSAGES = 2000
CHUNK_MESSAGES = 300
MAX_CHATS = 200
# «.v2» — в кеше текст с именами (02.12.2026). Старые записи хранили метки прошлых разговоров — не читаем их.
DIGEST_SOURCE = "telegram_chat.v2"


async def _chat_stats(db: AsyncSession, user: User, scope, start, end, student: Student | None, chat_id=None):
    q = (select(TelegramMessage.chat_id, TelegramChatSession.student_id,
                func.count(TelegramMessage.id).label("n"), func.max(TelegramMessage.created_at).label("last_at"))
         .outerjoin(TelegramChatSession, TelegramChatSession.id == TelegramMessage.session_id)
         .where(TelegramMessage.created_at >= start, TelegramMessage.created_at < end,
                TelegramMessage.raw_text.isnot(None))
         .group_by(TelegramMessage.chat_id, TelegramChatSession.student_id))
    if scope is not None:
        q = q.where(TelegramChatSession.student_id.in_(scope or []))
    elif user.role not in (UserRole.admin, UserRole.academic_head):
        q = q.where(TelegramChatSession.student_id.isnot(None))
    if student:
        q = q.where(TelegramChatSession.student_id == student.id)
    if chat_id:
        q = q.where(TelegramMessage.chat_id == chat_id)
    return (await db.execute(q.order_by(func.count(TelegramMessage.id).desc()).limit(MAX_CHATS))).all()


async def telegram_digest(ctx: ToolContext, *, start, end, student: Student | None, focus: str | None,
                          chat_id=None) -> ToolResult:
    stats = await _chat_stats(ctx.db, ctx.user, ctx.scope, start, end, student, chat_id)
    if not stats:
        return ToolResult(rows=[], total_rows=0, truncated=False, note="За период нет сообщений в доступных чатах.")
    total_messages = sum(s.n for s in stats)
    if len(stats) > BACKGROUND_CHATS or total_messages > BACKGROUND_MESSAGES:
        job = AssistantJob(
            id=uuid.uuid4(), user_id=ctx.user.id, thread_id=ctx.thread_id, kind="telegram_digest",
            params={"start": start.isoformat(), "end": end.isoformat(),
                    "student_id": str(student.id) if student else None, "focus": focus,
                    "chat_id": str(chat_id) if chat_id else None},
            status="queued", progress_total=len(stats),
        )
        ctx.db.add(job)
        await ctx.db.commit()
        from app.services.queue import get_arq_pool

        await (await get_arq_pool()).enqueue_job("assistant_digest_task", str(job.id))
        await ctx.emit({"type": "job", "job_id": str(job.id), "total": len(stats),
                        "text": f"Готовлю сводку по {len(stats)} чатам в фоне…"})
        return ToolResult(rows=[], total_rows=len(stats), truncated=False, extra={
            "background_job": str(job.id),
            "message": (f"Чатов {len(stats)}, сообщений {total_messages} — сводка считается в фоне, "
                        "пользователь видит прогресс и получит результат в этом диалоге. Скажи об этом коротко."),
        })

    async def progress(done: int, total: int) -> None:
        await ctx.emit({"type": "progress", "done": done, "total": total, "text": f"Обрабатываю {done}/{total} чатов…"})

    per_chat, overall = await run_digest(ctx.db, ctx.pseudo, stats, start, end, focus, progress)
    rows = [{"chat_id": str(c["chat_id"]), "student": c["student"], "messages": c["messages"],
             "summary": c["summary"]} for c in per_chat]
    return ToolResult(rows=rows, total_rows=len(rows), truncated=False,
                      note=f"Сообщений за период: {total_messages}.",
                      extra={"overall": overall},
                      sources=[{"type": "telegram_chat", "id": str(c["chat_id"])} for c in per_chat])


async def _register_people(db: AsyncSession, pseudo: Pseudonymizer, student_ids: set) -> None:
    if student_ids:
        for s in (await db.execute(select(Student).where(Student.id.in_(student_ids)))).scalars().all():
            pseudo.student(s.id, s.full_name)


async def run_digest(db: AsyncSession, pseudo: Pseudonymizer, stats, start, end, focus, progress):
    await _register_people(db, pseudo, {s.student_id for s in stats if s.student_id})
    staff = {u.id: u.name for u in (await db.execute(select(User).where(User.role != UserRole.student))).scalars().all()}
    from app.models.telegram_chat import TelegramChat

    titles = dict((await db.execute(select(TelegramChat.id, TelegramChat.title)
                                    .where(TelegramChat.id.in_({s.chat_id for s in stats})))).all())
    per_chat = []
    for i, stat in enumerate(stats, 1):
        summary = await _chat_summary(db, pseudo, staff, stat, start, end)
        per_chat.append({
            "chat_id": stat.chat_id, "messages": stat.n, "summary": summary,
            "student": (pseudo.student(stat.student_id, None) if stat.student_id
                        else f"чат без ученика «{pseudo.scrub(titles.get(stat.chat_id) or 'без названия')}»"),
        })
        await progress(i, len(stats))
    blocks = "\n".join(wrap_text_block("chat_summary", f"{c['student']} ({c['messages']} сообщ.): {c['summary']}",
                                       ref_id=str(c["chat_id"])) for c in per_chat)
    instructions = prompts.REDUCE_PROMPT + (f"\nАкцент: {focus}" if focus else "")
    overall, _ = await llm.complete(model=settings.AI_ASSISTANT_DIGEST_MODEL, instructions=instructions,
                                    text=blocks, max_output_tokens=1500)
    return per_chat, overall


async def _chat_summary(db: AsyncSession, pseudo: Pseudonymizer, staff: dict, stat, start, end) -> str:
    last = (await db.execute(
        select(TelegramMessage.id).where(TelegramMessage.chat_id == stat.chat_id,
                                         TelegramMessage.created_at >= start, TelegramMessage.created_at < end)
        .order_by(TelegramMessage.created_at.desc()).limit(1)
    )).scalar()
    # Участники чата получают метки этого разговора до чтения кеша: в кеше текст с настоящими именами
    # (метки прошлого разговора здесь значили бы других людей), и scrub заменит имена на свежие метки.
    for name, tg_id, uid in (await db.execute(
        select(TelegramMessage.sender_name, TelegramMessage.sender_tg_id, TelegramMessage.sent_by_user_id).distinct()
        .where(TelegramMessage.chat_id == stat.chat_id, TelegramMessage.created_at >= start,
               TelegramMessage.created_at < end)
    )).all():
        if uid:
            pseudo.staff(uid, staff.get(uid))
        elif name:
            pseudo.person(name, tg_id)
    cached = (await db.execute(select(AssistantDigest.summary).where(
        AssistantDigest.source_type == DIGEST_SOURCE, AssistantDigest.source_id == stat.chat_id,
        AssistantDigest.period_from == start, AssistantDigest.period_to == end,
        AssistantDigest.last_item_id == str(last),
    ))).scalar()
    if cached:
        return pseudo.scrub(cached)
    msgs = (await db.execute(
        select(TelegramMessage).where(TelegramMessage.chat_id == stat.chat_id,
                                      TelegramMessage.created_at >= start, TelegramMessage.created_at < end,
                                      TelegramMessage.raw_text.isnot(None))
        .order_by(TelegramMessage.created_at)
    )).scalars().all()
    lines = []
    for m in msgs:
        if m.sent_by_user_id:
            who = "сотрудник " + pseudo.staff(m.sent_by_user_id, staff.get(m.sent_by_user_id))
        else:
            who = pseudo.person(m.sender_name or "участник", m.sender_tg_id)
        lines.append(f"[{m.created_at:%d.%m %H:%M}] {who}: {pseudo.scrub(m.raw_text)[:1500]}")
    parts = []
    for i in range(0, len(lines), CHUNK_MESSAGES):
        text = wrap_text_block("telegram_chat", "\n".join(lines[i:i + CHUNK_MESSAGES]), ref_id=str(stat.chat_id))
        part, _ = await llm.complete(model=settings.AI_ASSISTANT_DIGEST_MODEL, instructions=prompts.MAP_PROMPT,
                                     text=text, max_output_tokens=600)
        parts.append(part)
    summary = parts[0] if len(parts) == 1 else "\n".join(parts)
    await db.execute(insert(AssistantDigest).values(
        id=uuid.uuid4(), source_type=DIGEST_SOURCE, source_id=stat.chat_id, period_from=start, period_to=end,
        last_item_id=str(last), content_hash=hashlib.sha256(summary.encode()).hexdigest(),
        summary=pseudo.restore(summary),  # с именами: метки живут только в этом разговоре
        message_count=len(msgs), model=settings.AI_ASSISTANT_DIGEST_MODEL,
        created_at=datetime.now(timezone.utc),
    ).on_conflict_do_nothing(constraint="uq_assistant_digests_key"))
    return summary


async def run_job(db: AsyncSession, job_id: uuid.UUID) -> None:
    """arq: фоновая сводка. Результат — текст для человека (имена восстановлены)."""
    from app.services.assistant.scope import scope_student_ids

    job = await db.get(AssistantJob, job_id)
    if not job or job.status not in ("queued", "running"):
        return
    user = await db.get(User, job.user_id)
    job.status = "running"
    await db.commit()
    try:
        scope = await scope_student_ids(db, user)
        start = datetime.fromisoformat(job.params["start"])
        end = datetime.fromisoformat(job.params["end"])
        student = await db.get(Student, uuid.UUID(job.params["student_id"])) if job.params.get("student_id") else None
        chat_id = uuid.UUID(job.params["chat_id"]) if job.params.get("chat_id") else None
        stats = await _chat_stats(db, user, scope, start, end, student, chat_id)
        pseudo = Pseudonymizer()

        async def progress(done: int, total: int) -> None:
            job.progress_done, job.progress_total = done, total
            await db.commit()

        per_chat, overall = await run_digest(db, pseudo, stats, start, end, job.params.get("focus"), progress)
        lines = [pseudo.restore(overall), "", "**По чатам:**"]
        lines += [f"- {pseudo.restore(c['student'])}: {pseudo.restore(c['summary'])}" for c in per_chat]
        job.result_text = "\n".join(lines)
        job.result_meta = {"chats": len(per_chat), "messages": sum(c["messages"] for c in per_chat)}
        job.status = "done"
    except Exception as e:  # pragma: no cover - фоновые ошибки видны в статусе
        job.status = "failed"
        job.error = str(e)[:500]
    job.finished_at = datetime.now(timezone.utc)
    await db.commit()
