"""Telegram-чаты учеников: последние сообщения, поиск, неотвеченные, сводка.

Тексты сообщений — только при AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED; без флага
доступны метаданные (кто, когда, сколько). Чаты без ученика видят только admin
и академ-хед — как во view assistant.telegram_messages.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal

from app.core.permissions import Action
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.models.telegram_chat import TelegramChat
from app.models.telegram_chat_session import TelegramChatSession
from app.models.telegram_message import TelegramMessage
from app.models.student import Student
from app.models.user import UserRole
from app.services.assistant.registry import ToolContext, ToolError, ToolResult, telegram_content_enabled, tool
from app.services.assistant.tools.common import (
    clamp_limit, clip, period_bounds, resolve_student, result, row, student_ref,
)

_UNBOUND_ROLES = (UserRole.admin, UserRole.academic_head)


def _scope_condition(ctx: ToolContext):
    """Фильтр сообщений/чатов по скоупу (через сессию чата)."""
    if ctx.scope is None:
        if ctx.user.role in _UNBOUND_ROLES:
            return None
        return TelegramChatSession.student_id.isnot(None)
    if not ctx.scope:
        return TelegramChatSession.student_id.in_([])
    return TelegramChatSession.student_id.in_(ctx.scope)


async def _register_staff(ctx: ToolContext, messages: list) -> None:
    """Метки сотрудников-отправителей с именами: иначе в таблице для человека осталось бы «U1»."""
    from app.models.user import User

    ids = {m.sent_by_user_id for m in messages if getattr(m, "sent_by_user_id", None)}
    if not ids:
        return
    for uid, name in (await ctx.db.execute(select(User.id, User.name).where(User.id.in_(ids)))).all():
        ctx.pseudo.staff(uid, name)


def _sender(ctx: ToolContext, m: TelegramMessage, student: Student | None) -> str:
    if m.sent_by_user_id:
        return "сотрудник " + (ctx.pseudo.staff(m.sent_by_user_id, None) or "")
    name = (m.sender_name or "").strip()
    if student and name and name.split()[0].lower() in (student.full_name or "").lower():
        return "ученик " + student_ref(ctx, student)
    return "участник " + ctx.pseudo.person(name or "без имени", m.sender_tg_id)


def message_display(ctx: ToolContext, rows: list[dict], total: int) -> str:
    from app.services.assistant.display import restored_table

    cols = [("at", "Когда"), ("student", "Ученик"), ("sender", "Кто"), ("text", "Текст")]
    return restored_table(ctx.pseudo.restore, rows, cols, total)


def _message_row(ctx: ToolContext, m: TelegramMessage, student: Student | None, *, with_text: bool) -> dict:
    data = row(message_id=m.id, chat_id=m.chat_id, at=m.created_at, sender=_sender(ctx, m, student),
               is_staff=bool(m.sent_by_user_id), type=m.message_type,
               student=student_ref(ctx, student) if student else None)
    if with_text:
        data["text"] = clip(ctx.pseudo.scrub(m.raw_text), 1500) or ""
    return data


class LastMessagesParams(BaseModel):
    student: str | None = Field(None, description="Ученик: метка S1, id или имя. Если пусто — по всем доступным чатам")
    who: Literal["any", "client", "staff"] = Field("any", description="client — ученик/родитель, staff — сотрудники")
    limit: int = 10


@tool("get_last_messages",
      "Последние сообщения в Telegram-чатах (по ученику или по всем доступным). Отвечает на «что последним написал/ответил…».",
      LastMessagesParams, permission=("telegram_chats", Action.view), available=telegram_content_enabled, source="telegram_message",
      status_text="Смотрю Telegram-чаты…")
async def get_last_messages(ctx: ToolContext, p: LastMessagesParams) -> ToolResult:
    student = await resolve_student(ctx, p.student, required=False)
    q = (select(TelegramMessage, Student)
         .outerjoin(TelegramChatSession, TelegramChatSession.id == TelegramMessage.session_id)
         .outerjoin(Student, Student.id == TelegramChatSession.student_id))
    cond = _scope_condition(ctx)
    if cond is not None:
        q = q.where(cond)
    if student:
        q = q.where(TelegramChatSession.student_id == student.id)
    if p.who == "client":
        q = q.where(TelegramMessage.sent_by_user_id.is_(None))
    elif p.who == "staff":
        q = q.where(TelegramMessage.sent_by_user_id.isnot(None))
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await ctx.db.execute(q.order_by(TelegramMessage.created_at.desc()).limit(clamp_limit(p.limit)))).all()
    await _register_staff(ctx, [m for m, _ in rows])
    out = [_message_row(ctx, m, s, with_text=True) for m, s in rows]
    res = result(out, total, sources=[{"type": "telegram_message", "id": str(m.id)} for m, _ in rows])
    res.display = message_display(ctx, out, total)
    return res


class SearchTelegramParams(BaseModel):
    query: str = Field(description="Слова для поиска в тексте сообщений")
    student: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    limit: int = 20


@tool("search_telegram",
      "Поиск по тексту сообщений Telegram-чатов (точные слова и похожие написания).",
      SearchTelegramParams, permission=("telegram_chats", Action.view), available=telegram_content_enabled, source="telegram_message",
      status_text="Ищу в Telegram-чатах…")
async def search_telegram(ctx: ToolContext, p: SearchTelegramParams) -> ToolResult:
    needle = ctx.pseudo.restore(p.query).strip()
    if len(needle) < 2:
        raise ToolError("Слишком короткий запрос")
    student = await resolve_student(ctx, p.student, required=False)
    q = (select(TelegramMessage, Student)
         .outerjoin(TelegramChatSession, TelegramChatSession.id == TelegramMessage.session_id)
         .outerjoin(Student, Student.id == TelegramChatSession.student_id)
         .where(or_(TelegramMessage.raw_text.ilike(f"%{needle}%"),
                    func.word_similarity(needle, TelegramMessage.raw_text) > 0.5)))
    cond = _scope_condition(ctx)
    if cond is not None:
        q = q.where(cond)
    if student:
        q = q.where(TelegramChatSession.student_id == student.id)
    if p.date_from or p.date_to:
        start, end = period_bounds(p.date_from, p.date_to)
        q = q.where(TelegramMessage.created_at >= start, TelegramMessage.created_at < end)
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await ctx.db.execute(q.order_by(TelegramMessage.created_at.desc()).limit(clamp_limit(p.limit)))).all()
    await _register_staff(ctx, [m for m, _ in rows])
    out = [_message_row(ctx, m, s, with_text=True) for m, s in rows]
    sources = [{"type": "telegram_message", "id": str(m.id)} for m, _ in rows]
    from app.services.assistant import vector

    if await vector.enabled(ctx.db):
        since, until = period_bounds(p.date_from, p.date_to) if (p.date_from or p.date_to) else (None, None)
        found = await vector.search(ctx.db, ctx.user, ctx.scope, p.query, source_types=("telegram_message",),
                                    student_id=student.id if student else None, since=since, until=until)
        names = {s.id: s for s in (await ctx.db.execute(
            select(Student).where(Student.id.in_({f["student_id"] for f in found if f["student_id"]}))
        )).scalars().all()}
        vec_rows = [row(student=student_ref(ctx, names.get(f["student_id"])) if names.get(f["student_id"]) else None,
                        fragment=clip(ctx.pseudo.scrub(f["text"]), 1200), similarity=round(float(f["score"]), 3))
                    for f in found]
        out = vector.rrf(vec_rows, out, key=lambda r: (r.get("student"), (r.get("text") or r.get("fragment") or "")[:60]),
                         limit=clamp_limit(p.limit))
        return result(out, max(total, len(out)), sources=sources,
                      note="Поиск по смыслу (фрагменты переписки) и по словам.")
    return result(out, total, sources=sources)


class UnansweredParams(BaseModel):
    min_hours: int = Field(4, description="Сколько часов без ответа сотрудника считать «неотвеченным»")
    limit: int = 30


@tool("unanswered_chats",
      "Чаты, где последнее сообщение от ученика/родителя и сотрудники не ответили дольше min_hours.",
      UnansweredParams, permission=("telegram_chats", Action.view), source="telegram_chat", status_text="Ищу неотвеченные чаты…")
async def unanswered_chats(ctx: ToolContext, p: UnansweredParams) -> ToolResult:
    last = (select(TelegramMessage.chat_id, func.max(TelegramMessage.created_at).label("last_at"))
            .group_by(TelegramMessage.chat_id).subquery())
    m = aliased(TelegramMessage)
    threshold = datetime.now(timezone.utc) - timedelta(hours=max(0, p.min_hours))
    q = (select(m, TelegramChat, Student)
         .join(last, and_(last.c.chat_id == m.chat_id, last.c.last_at == m.created_at))
         .join(TelegramChat, TelegramChat.id == m.chat_id)
         .outerjoin(TelegramChatSession, TelegramChatSession.id == m.session_id)
         .outerjoin(Student, Student.id == TelegramChatSession.student_id)
         .where(m.sent_by_user_id.is_(None), m.created_at < threshold, TelegramChat.status == "active"))
    cond = _scope_condition(ctx)
    if cond is not None:
        q = q.where(cond)
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await ctx.db.execute(q.order_by(m.created_at).limit(clamp_limit(p.limit)))).all()
    now = datetime.now(timezone.utc)
    show_text = settings.AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED
    out = []
    for msg, chat, student in rows:
        r = _message_row(ctx, msg, student, with_text=show_text)
        r["waiting_hours"] = int((now - msg.created_at).total_seconds() // 3600)
        r["link"] = f"/telegram-inbox/{chat.id}"
        out.append(r)
    res = result(out, total, sources=[{"type": "telegram_chat", "id": str(chat.id)} for _, chat, _ in rows])
    from app.services.assistant.display import restored_table

    res.display = restored_table(ctx.pseudo.restore, out, [("student", "Ученик"), ("at", "Последнее сообщение"),
                                                           ("waiting_hours", "Ждёт, ч"), ("link", "Чат")], total)
    return res


class DigestParams(BaseModel):
    date_from: date | None = Field(None, description="Начало периода (по умолчанию 7 дней назад)")
    date_to: date | None = Field(None, description="Конец периода включительно (по умолчанию сегодня)")
    student: str | None = Field(None, description="Только чат этого ученика")
    focus: str | None = Field(None, description="На чём сделать акцент: проблемы, оплаты, документы…")


@tool("telegram_digest",
      "Сводка по Telegram-чатам за период: по каждому чату отдельно, затем общая. Сырые сообщения не отдаются — "
      "только готовые сводки. Большие периоды считаются в фоне, пользователь увидит прогресс.",
      DigestParams, permission=("telegram_chats", Action.view), available=telegram_content_enabled, source="telegram_digest",
      status_text="Готовлю сводку по Telegram-чатам…")
async def telegram_digest(ctx: ToolContext, p: DigestParams) -> ToolResult:
    from app.services.assistant import digest

    student = await resolve_student(ctx, p.student, required=False)
    start, end = period_bounds(p.date_from, p.date_to)
    return await digest.telegram_digest(ctx, start=start, end=end, student=student,
                                        focus=ctx.pseudo.restore(p.focus) if p.focus else None)
