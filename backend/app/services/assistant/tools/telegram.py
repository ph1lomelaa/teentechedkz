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


async def resolve_chat(ctx: ToolContext, chat: str | None) -> TelegramChat | None:
    """Чат по названию («Бекзат Жумабек — Инара»), только в скоупе. Совпадение по основам слов: имя в вопросе
    могло прийти полным ФИО («Раимбекова Инара»), а в названии — только «Инара»; берём чат с наибольшим
    числом совпавших слов."""
    if not chat:
        return None
    raw = ctx.pseudo.restore(chat).lower().replace("ё", "е")
    stems = {w[:5] for w in "".join(c if c.isalnum() else " " for c in raw).split() if len(w) >= 3}
    if not stems:
        return None
    q = (select(TelegramChat).distinct()
         .outerjoin(TelegramChatSession, TelegramChatSession.chat_id == TelegramChat.id)
         .where(TelegramChat.title.isnot(None)))
    cond = _scope_condition(ctx)
    if cond is not None:
        q = q.where(cond)
    # Доля слов названия, нашедшихся в запросе: «Бекзат Жумабек — Инара» (3 из 3) лучше, чем
    # «TeenTechEd · [ТЕСТ] Алимов Бекзат Нурланович» (1 из 5), даже если запрос развернулся в полное ФИО.
    scored = []
    for c in (await ctx.db.execute(q)).scalars().all():
        title = (c.title or "").lower().replace("ё", "е")
        words = {w[:5] for w in "".join(ch if ch.isalnum() else " " for ch in title).split() if len(w) >= 3}
        hits = len(words & stems)
        if hits >= min(2, len(stems), len(words)):
            scored.append((hits / len(words), c))
    best = max((sc for sc, _ in scored), default=0)
    found = [c for sc, c in scored if sc == best and sc >= 0.5]
    if not found:
        raise ToolError(f"Чат с названием «{ctx.pseudo.scrub(chat)}» не найден среди доступных. "
                        "Попробуйте имя ученика (student) или другое слово из названия.")
    if len(found) > 1:
        titles = "; ".join(ctx.pseudo.scrub(c.title or "без названия") for c in found[:5])
        raise ToolError(f"Под «{ctx.pseudo.scrub(chat)}» подходят несколько чатов: {titles}. Уточните у пользователя.")
    return found[0]


def message_display(ctx: ToolContext, rows: list[dict], total: int) -> str:
    from app.services.assistant.display import restored_table

    cols = [("at", "Когда"), ("student", "Ученик"), ("sender", "Кто"), ("text", "Текст")]
    # «Кто: ученик Оспанов Ержан» рядом с колонкой «Ученик» — повтор; пишем просто «ученик».
    rows = [{**r, "sender": "ученик"} if r.get("student") and r.get("sender") == f"ученик {r['student']}" else r
            for r in rows]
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
    chat: str | None = Field(None, description="Название чата, если он не привязан к ученику (слова из названия)")
    who: Literal["any", "client", "staff"] = Field("any", description="client — ученик/родитель, staff — сотрудники")
    limit: int = 10


@tool("get_last_messages",
      "Последние сообщения в Telegram-чатах (по ученику или по всем доступным). Отвечает на «что последним написал/ответил…».",
      LastMessagesParams, permission=("telegram_chats", Action.view), available=telegram_content_enabled, source="telegram_message",
      status_text="Смотрю Telegram-чаты…")
async def get_last_messages(ctx: ToolContext, p: LastMessagesParams) -> ToolResult:
    student = await resolve_student(ctx, p.student, required=False)
    chat = await resolve_chat(ctx, p.chat)
    q = (select(TelegramMessage, Student)
         .outerjoin(TelegramChatSession, TelegramChatSession.id == TelegramMessage.session_id)
         .outerjoin(Student, Student.id == TelegramChatSession.student_id))
    cond = _scope_condition(ctx)
    if cond is not None:
        q = q.where(cond)
    if student:
        q = q.where(TelegramChatSession.student_id == student.id)
    if chat:
        q = q.where(TelegramMessage.chat_id == chat.id)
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


def chat_has_student(res: ToolResult) -> bool:
    return any(not str(r.get("student", "")).startswith("чат без ученика") for r in res.rows)


class DigestParams(BaseModel):
    date_from: date | None = Field(None, description="Начало периода (по умолчанию 7 дней назад; для одного ученика/чата — 90)")
    date_to: date | None = Field(None, description="Конец периода включительно (по умолчанию сегодня)")
    student: str | None = Field(None, description="Только чат этого ученика")
    chat: str | None = Field(None, description="Только этот чат — по словам из названия (для чатов без ученика)")
    focus: str | None = Field(None, description="На чём сделать акцент: проблемы, оплаты, документы…")


@tool("telegram_digest",
      "Сводка по Telegram-чатам за период: по каждому чату отдельно (о чём говорили, договорились, что сделать, "
      "без ответа), затем общая. Для «о чём говорили / что делать» по ученику или чату. Сырые сообщения не "
      "отдаются — только готовые сводки. Большие периоды считаются в фоне, пользователь увидит прогресс.",
      DigestParams, permission=("telegram_chats", Action.view), available=telegram_content_enabled, source="telegram_digest",
      status_text="Готовлю сводку по Telegram-чатам…")
async def telegram_digest(ctx: ToolContext, p: DigestParams) -> ToolResult:
    from app.services.assistant import digest

    chat = await resolve_chat(ctx, p.chat)
    # Чат по названию точнее ученика: имя из названия чата может совпасть с другим учеником.
    student = None if chat else await resolve_student(ctx, p.student, required=False)
    # Один ученик/чат: «о чём говорили» — это вся недавняя переписка, а не только последняя неделя.
    start, end = period_bounds(p.date_from, p.date_to, default_days=90 if (student or chat) else 7)
    res = await digest.telegram_digest(ctx, start=start, end=end, student=student, chat_id=chat.id if chat else None,
                                       focus=ctx.pseudo.restore(p.focus) if p.focus else None)
    res.extra = {**(res.extra or {}), "period": f"{p.date_from or start.date()} — {p.date_to or (end.date() - timedelta(days=1))}"}
    if (student or chat) and res.rows:
        res.extra["how_to_answer"] = ("Перескажи сводку чата почти полностью, своими словами и по тем же блокам: что "
                                      "обсуждали, о чём договорились (что уже сделано), что сделать — кому и к какому "
                                      "сроку, что осталось без ответа. Сохрани конкретику: вузы, баллы, сроки, дни и время.")
    if chat and not chat_has_student(res):
        res.extra["chat_note"] = "Чат не привязан к ученику платформы."
    return res


# ---------------------------------------------------------------- telegram (один инструмент для модели)
class TelegramParams(BaseModel):
    mode: Literal["last", "unanswered", "digest"] = Field(
        description="last — последние сообщения («что написал/ответили»); unanswered — чаты без ответа "
                    "сотрудника; digest — сводка «о чём говорили / договорились / что сделать»")
    student: str | None = Field(None, description="Ученик: метка S1, id или имя")
    chat: str | None = Field(None, description="Чат без ученика — слова из названия")
    who: Literal["any", "client", "staff"] = Field("any", description="last: client — ученик/родитель, staff — сотрудники")
    limit: int = Field(10, description="last: сколько сообщений")
    min_hours: int = Field(4, description="unanswered: сколько часов без ответа")
    date_from: date | None = Field(None, description="digest: начало периода")
    date_to: date | None = Field(None, description="digest: конец периода")
    focus: str | None = Field(None, description="digest: акцент (оплаты, документы, проблемы)")


@tool("telegram",
      "Telegram-чаты учеников: mode=last — последние сообщения; mode=unanswered — кто ждёт ответа; "
      "mode=digest — сводка переписки за период (по ученику, чату или всем).",
      TelegramParams, permission=("telegram_chats", Action.view), source="telegram_message",
      status_text="Смотрю Telegram-чаты…")
async def telegram(ctx: ToolContext, p: TelegramParams) -> ToolResult:
    from app.services.assistant.registry import get_tool, tool_allowed

    if p.mode == "unanswered":
        name, args = "unanswered_chats", {"min_hours": p.min_hours, "limit": 30}
    elif p.mode == "last":
        name, args = "get_last_messages", {"student": p.student, "chat": p.chat, "who": p.who, "limit": p.limit}
    else:
        name, args = "telegram_digest", {"student": p.student, "chat": p.chat, "date_from": p.date_from,
                                         "date_to": p.date_to, "focus": p.focus}
    t = get_tool(name)
    if t is None or not tool_allowed(t, ctx.user, ctx.grants):
        if p.mode != "unanswered" and not telegram_content_enabled(ctx.user):
            raise ToolError("Тексты Telegram-переписки ассистенту сейчас не открыты. Можно узнать, какие чаты ждут "
                            "ответа (mode=unanswered), или открыть чат в разделе «Чаты».")
        raise ToolError("Нет доступа к Telegram-чатам у роли пользователя")
    return await t.func(ctx, t.params(**args))
