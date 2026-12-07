"""Универсальные инструменты ассистента v2: find · get_record · describe_data · search_text.

Вместо десятка узких (поиск ученика, профиль, заявки, роадмап, список сотрудников, нагрузка…)
модель получает несколько общих — так делают OpenAI и Shopify («меньше инструментов — лучше»).
get_record собирает карточку из существующих узких инструментов, каждый — со своей проверкой прав.
Ответы несут hint — подсказку «что делать дальше» прямо в момент (JIT-инструкции).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select

from app.core.permissions import Action
from app.models.mentor_assignment import MentorAssignment
from app.services.platform_query.team import active_member
from app.models.student import Student
from app.models.student_task import StudentTask
from app.models.telegram_chat import TelegramChat
from app.models.telegram_chat_session import TelegramChatSession
from app.models.university import University
from app.models.user import User, UserRole
from app.services.assistant.registry import ToolContext, ToolError, ToolResult, get_tool, tool, tool_allowed
from app.services.assistant.scope import apply_scope
from app.services.assistant.tools.common import clamp_limit, row, staff_ref, student_ref, today

SECTION_ROWS = 10
_CLOSED = ("done", "accepted", "cancelled")


async def _sub(ctx: ToolContext, name: str, **params) -> dict:
    """Вызов узкого инструмента внутри общего — с его проверкой прав. Ошибка/нет прав → пометка в разделе."""
    t = get_tool(name)
    if t is None or not tool_allowed(t, ctx.user, ctx.grants):
        return {"unavailable": "нет доступа у роли пользователя"}
    try:
        res = await t.func(ctx, t.params(**params))
    except ToolError as e:
        return {"error": str(e)}
    out: dict = {"rows": res.rows[:SECTION_ROWS], "total_rows": res.total_rows}
    if res.total_rows > SECTION_ROWS or res.truncated:
        out["truncated"] = True
    if res.note:
        out["note"] = res.note
    for k, v in (res.extra or {}).items():
        if k != "итог":
            out[k] = v
    return out


def _entity_from_label(ctx: ToolContext, ref: str) -> dict | None:
    entry = ctx.pseudo.entries.get((ref or "").strip())
    if entry and entry.get("kind") in ("student", "staff") and entry.get("id"):
        return entry
    return None


# ---------------------------------------------------------------- find
class FindParams(BaseModel):
    query: str = Field("", description="Имя, фамилия, название или метка (S1, U2, N1) в любом падеже. "
                                       "Пусто — перечислить (например, сотрудников роли)")
    kinds: list[Literal["student", "staff", "university", "country", "chat"]] | None = Field(
        None, description="Что искать; по умолчанию ученики и сотрудники. chat — Telegram-чаты без ученика")
    role: Literal["admin", "mzk_manager", "academic_head", "finance_manager", "mentor"] | None = Field(
        None, description="Для сотрудников: только эта роль")
    include_archived: bool = False
    limit: int = 20


@tool("find",
      "Найти что угодно по названию: учеников и сотрудников (с падежами, по части ФИО), вузы, страны, "
      "Telegram-чаты без привязки к ученику. Возвращает метку, тип и подпись (роль, год поступления). "
      "Сотрудников роли — kinds=[staff], role=…, query пустой.",
      FindParams, status_text="Ищу в платформе…")
async def find(ctx: ToolContext, p: FindParams) -> ToolResult:
    from app.services.assistant.entities import build_index, staff_subtitle

    kinds = set(p.kinds or ["student", "staff"])
    query = ctx.pseudo.restore(p.query).strip()
    limit = clamp_limit(p.limit)
    rows: list[dict] = []
    hints: list[str] = []
    labelled = _entity_from_label(ctx, p.query)
    if labelled:
        query = labelled["name"]

    if kinds & {"student", "staff"}:
        if not ctx.can("students", Action.view):
            kinds.discard("student")
        if query:
            index = await build_index(ctx.db, ctx.scope if "student" in kinds else [],
                                      include_archived=p.include_archived)
            matched = index.match(query, kinds=kinds & {"student", "staff"})
            if not matched and len(query) >= 3:
                matched = await _fuzzy(ctx, query, kinds, p.include_archived)
            for c in matched[:limit]:
                if c.kind == "staff":
                    rows.append(row(ref=ctx.pseudo.staff(c.id, c.name), kind="сотрудник", about=c.subtitle))
                else:
                    rows.append(row(ref=ctx.pseudo.student(c.id, c.name), kind="ученик", about=c.subtitle,
                                    link=f"/workspace/students/{c.id}"))
        elif "staff" in kinds:
            q = select(User).where(User.role != UserRole.student, User.is_active == True)  # noqa: E712
            if p.role:
                q = q.where(User.role == p.role)
            users = (await ctx.db.execute(q.order_by(User.role, User.name).limit(limit))).scalars().all()
            rows += [row(ref=staff_ref(ctx, u), kind="сотрудник", about=staff_subtitle(u)) for u in users]
        if any(r["kind"] == "сотрудник" for r in rows):
            hints.append("Всё о сотруднике (ученики, задачи, просрочки) — get_record(ref). Разбивки его учеников — "
                         "query_metric metric=students filters={lead_mentor: метка} или metric=student_tasks "
                         "filters={assignee: метка}.")
        if any(r["kind"] == "ученик" for r in rows):
            hints.append("Всё об ученике — get_record(ref).")
        if len(rows) > 1 and query:
            hints.append("Подходят несколько — уточните у пользователя или ответьте по каждому отдельно.")

    if "university" in kinds and query:
        us = (await ctx.db.execute(select(University).where(
            or_(University.name.ilike(f"%{query}%"), func.similarity(University.name, query) > 0.3))
            .order_by(func.similarity(University.name, query).desc()).limit(limit))).scalars().all()
        rows += [row(ref=str(u.id), kind="вуз", about=f"{u.name}, {u.country_name or ''} {u.city or ''}".strip(" ,"))
                 for u in us]

    if "country" in kinds and query:
        from app.services.assistant.semantic import canonical_country

        rows.append(row(ref=canonical_country(query), kind="страна",
                        about="каноническое название для фильтра country в query_metric"))

    if "chat" in kinds:
        role = getattr(ctx.user.role, "value", ctx.user.role)
        if role not in ("admin", "academic_head"):
            raise ToolError("Список чатов без ученика доступен администратору и академическому руководителю")
        linked = exists().where(TelegramChatSession.chat_id == TelegramChat.id,
                                TelegramChatSession.student_id.isnot(None))
        q = select(TelegramChat).where(~linked)
        if query:
            q = q.where(TelegramChat.title.ilike(f"%{query}%"))
        chats = (await ctx.db.execute(q.order_by(TelegramChat.updated_at.desc()).limit(limit))).scalars().all()
        rows += [row(ref=str(c.id), kind="чат без ученика", about=ctx.pseudo.scrub(c.title or "без названия"),
                     status=getattr(c.status, "value", c.status), updated_at=c.updated_at) for c in chats]
        hints.append("Это Telegram-чаты, не привязанные к карточке ученика: их можно привязать в разделе «Чаты».")

    if not rows:
        what = ", ".join(sorted(kinds))
        raise ToolError(f"Ничего не найдено по «{query}» ({what}). Попробуйте другую часть имени или kinds.")
    res = ToolResult(rows=rows, total_rows=len(rows))
    if hints:
        res.extra["hint"] = " ".join(hints)
    return res


async def _fuzzy(ctx: ToolContext, query: str, kinds: set[str], include_archived: bool) -> list:
    """Запасной поиск по триграммам (опечатки, латиница)."""
    from app.services.assistant.entities import Candidate, _significant, _student_subtitle, staff_subtitle

    out = []
    if "student" in kinds:
        sim = func.similarity(Student.full_name, query)
        q = select(Student).where(sim > 0.3)
        if not include_archived:
            q = q.where(Student.is_archived == False)  # noqa: E712
        q = apply_scope(q, Student.id, ctx.scope).order_by(sim.desc()).limit(5)
        out += [Candidate("student", s.id, s.full_name, _student_subtitle(s), _significant(s.full_name))
                for s in (await ctx.db.execute(q)).scalars().all()]
    if "staff" in kinds:
        sim = func.similarity(User.name, query)
        q = select(User).where(User.role != UserRole.student, sim > 0.3).order_by(sim.desc()).limit(5)
        out += [Candidate("staff", u.id, u.name, staff_subtitle(u), _significant(u.name))
                for u in (await ctx.db.execute(q)).scalars().all()]
    return out


# ---------------------------------------------------------------- get_record
class RecordParams(BaseModel):
    ref: str = Field(description="Метка (S1 — ученик, U2 — сотрудник, N1 — имя из вопроса), id или имя")
    sections: list[str] | None = Field(
        None, description="Только эти разделы. Ученик: profile, roadmap, tasks, applications, universities, "
                          "portfolio, meetings, messages, finance, confidential. Сотрудник: load, students, tasks, "
                          "chats. Пусто — все (кроме confidential).")


@tool("get_record",
      "Всё о человеке одним вызовом. Ученик: профиль, команда и ментор, статус договора, роадмап, открытые и "
      "просроченные задачи, заявки в вузы, встречи, последние сообщения. Сотрудник: роль, сколько учеников "
      "(с разбивкой по ролям), список учеников, открытые и просроченные задачи.",
      RecordParams, status_text="Собираю карточку…")
async def get_record(ctx: ToolContext, p: RecordParams) -> ToolResult:
    entry = _entity_from_label(ctx, p.ref)
    kind = entry["kind"] if entry else None
    ref = p.ref
    if kind is None:
        found = await find(ctx, FindParams(query=p.ref))
        people = [r for r in found.rows if r["kind"] in ("ученик", "сотрудник")]
        if len(people) != 1:
            options = "; ".join(f"{r['ref']} ({r['about']})" for r in people[:8])
            raise ToolError(f"Подходят несколько: {options}. Уточните, о ком речь.")
        ref = people[0]["ref"]
        kind = "staff" if people[0]["kind"] == "сотрудник" else "student"
    want = set(p.sections or [])
    if kind == "staff":
        return await _staff_record(ctx, ref, want)
    return await _student_record(ctx, ref, want)


async def _student_record(ctx: ToolContext, ref: str, want: set[str]) -> ToolResult:
    from app.services.assistant.tools.common import resolve_student

    s = await resolve_student(ctx, ref)
    label = student_ref(ctx, s)
    sections: dict[str, dict] = {}

    def on(name: str) -> bool:
        return not want or name in want

    if on("profile"):
        sections["profile"] = await _sub(ctx, "get_student_profile", student=label)
    if on("roadmap"):
        sections["roadmap"] = await _sub(ctx, "student_roadmap_progress", student=label)
    if on("tasks"):
        tasks = (await ctx.db.execute(select(StudentTask).where(
            StudentTask.student_id == s.id, StudentTask.status.notin_(_CLOSED)
        ).order_by(StudentTask.due_date.asc().nullslast()).limit(SECTION_ROWS))).scalars().all()
        d = today()
        sections["open_tasks"] = {"rows": [row(task=ctx.pseudo.scrub(t.task_text[:200]), status=getattr(t.status, "value", t.status),
                                                due_date=t.due_date, overdue=bool(t.due_date and t.due_date < d) or None)
                                            for t in tasks]}
    if on("applications"):
        sections["applications"] = await _sub(ctx, "student_applications", student=label)
    if on("universities"):
        sections["universities"] = await _sub(ctx, "student_universities", student=label)
    if on("portfolio"):
        sections["portfolio"] = await _sub(ctx, "portfolio_activities", student=label, limit=10)
    if on("meetings"):
        sections["meetings"] = await _sub(ctx, "list_meetings", student=label, limit=5)
    if on("messages"):
        sections["messages"] = await _sub(ctx, "get_last_messages", student=label, limit=3)
    if want and "finance" in want or not want and ctx.can("finance", Action.view):
        sections["finance"] = await _sub(ctx, "contract_summary", student=label)
    if "confidential" in want:
        sections["confidential"] = await _sub(ctx, "get_confidential_notes", student=label)
    res = ToolResult(rows=[row(ref=label, kind="ученик", link=f"/workspace/students/{s.id}")], total_rows=1,
                     sources=[{"type": "student", "id": str(s.id)}])
    res.extra["sections"] = sections
    res.extra["hint"] = ("Сводка об ученике: статус, ведущий ментор (profile.team), открытые и просроченные задачи, "
                         "следующий шаг из open_tasks/roadmap, а не общими словами. Раздел с unavailable — нет доступа "
                         "у роли, так и скажите.")
    return res


async def _staff_record(ctx: ToolContext, ref: str, want: set[str]) -> ToolResult:
    from app.services.assistant.entities import staff_subtitle
    from app.services.assistant.tools.students import resolve_staff

    u = await resolve_staff(ctx, ref)
    label = staff_ref(ctx, u)
    sections: dict[str, dict] = {}
    if ctx.scope is not None and u.id != ctx.user.id and getattr(ctx.user.role, "value", ctx.user.role) == "mentor":
        from app.services.assistant.tools.metrics import FOREIGN_STAFF

        res = ToolResult(rows=[row(ref=label, kind="сотрудник", about=staff_subtitle(u))], total_rows=1)
        res.extra["access"] = FOREIGN_STAFF
        return res

    def on(name: str) -> bool:
        return not want or name in want

    if on("load") or on("students"):
        q = (select(MentorAssignment.role, Student)
             .join(Student, Student.id == MentorAssignment.student_id)
             .where(MentorAssignment.mentor_id == u.id, active_member(),
                    Student.is_archived == False))  # noqa: E712
        q = apply_scope(q, MentorAssignment.student_id, ctx.scope)
        items = (await ctx.db.execute(q.order_by(Student.full_name))).all()
        by_role: dict[str, int] = {}
        seen = set()
        for role, st in items:
            by_role[getattr(role, "value", role)] = by_role.get(getattr(role, "value", role), 0) + 1
            seen.add(st.id)
        from app.services.assistant.entities import SPECIALTY_RU

        years: dict = {}
        for st_id in seen:
            st = next(x for _, x in items if x.id == st_id)
            years[st.intake_year or "не указан"] = years.get(st.intake_year or "не указан", 0) + 1
        # «Сколько учеников у человека» — как фильтр «Ответственный» общей базы: команда плюс подтверждённые
        # связи из Notion (services/platform_query), а не только назначения.
        from app.services.platform_query.students import responsible_student_ids

        everyone = await responsible_student_ids(ctx.db, [u.id])
        if ctx.scope is not None:
            everyone &= set(ctx.scope)
        if everyone:
            active = set((await ctx.db.execute(select(Student.id).where(
                Student.id.in_(everyone), Student.is_archived == False))).scalars())  # noqa: E712
        else:
            active = set()
        notion_only = len(active - seen)
        sections["load"] = {"students_total": len(active), "по_году_поступления": years,
                            "в_роли": {f"{SPECIALTY_RU.get(k, k)} ментор" if k != "mzk" else "МЗК": n
                                       for k, n in by_role.items()}}
        if notion_only:
            sections["load"]["из_Notion_без_роли_в_команде"] = notion_only
        if ctx.scope is not None:
            sections["load"]["note"] = "только ученики, которых видит пользователь"
        if on("students"):
            uniq = {st.id: (role, st) for role, st in items}
            sections["students"] = {
                "rows": [row(student=student_ref(ctx, st), role=getattr(r, "value", r), intake_year=st.intake_year)
                         for r, st in list(uniq.values())[:30]],
                "total_rows": len(uniq)}
    # «Нагрузка» сотрудника — это и ученики, и задачи: раздел load всегда тянет за собой задачи.
    if on("tasks") or on("load"):
        d = today()
        q = select(StudentTask).where(StudentTask.assignee_id == u.id, StudentTask.status.notin_(_CLOSED))
        q = apply_scope(q, StudentTask.student_id, ctx.scope)
        tasks = (await ctx.db.execute(q.order_by(StudentTask.due_date.asc().nullslast()))).scalars().all()
        overdue = [t for t in tasks if t.due_date and t.due_date < d]
        names = {}
        if tasks:
            ids = {t.student_id for t in tasks if t.student_id}
            names = {s.id: s for s in (await ctx.db.execute(select(Student).where(Student.id.in_(ids)))).scalars()}
        sections["tasks"] = {
            "open_total": len(tasks), "overdue_total": len(overdue),
            "rows": [row(task=ctx.pseudo.scrub(t.task_text[:200]), student=student_ref(ctx, names.get(t.student_id)) if t.student_id in names else None,
                         due_date=t.due_date, overdue=bool(t.due_date and t.due_date < d) or None)
                     for t in (overdue + [t for t in tasks if t not in overdue])[:SECTION_ROWS]]}
    role = getattr(ctx.user.role, "value", ctx.user.role)
    if on("chats") and role in ("admin", "academic_head"):
        sections["unlinked_chats"] = await _chats_mentioning(ctx, u.name)
    res = ToolResult(rows=[row(ref=label, kind="сотрудник", about=staff_subtitle(u))], total_rows=1)
    res.extra["sections"] = sections
    hint = ("Начни с того, кто это: роль и специализации из «about» (например, «ведущий ментор и ментор по "
            "портфолио»). students_total — все его ученики, как фильтр «Ответственный» в общей базе. Разбивку "
            f"(по странам, годам, статусам) — query_metric metric=students filters={{responsible: {label}}} group_by=[…].")
    if ctx.scope is not None:
        hint += (" Пользователь видит только своих учеников: числа выше — только среди них. Если сотрудник чужой, "
                 "скажите, что его учеников целиком вам не видно, а не «у него 0».")
    res.extra["hint"] = hint
    return res


async def _chats_mentioning(ctx: ToolContext, name: str) -> dict:
    """Telegram-чаты без привязки к ученику, в названии которых есть имя/фамилия человека."""
    from app.services.assistant.entities import _significant

    words = [w for w in _significant(name)]
    if not words:
        return {"rows": []}
    linked = exists().where(TelegramChatSession.chat_id == TelegramChat.id, TelegramChatSession.student_id.isnot(None))
    title = func.lower(func.translate(TelegramChat.title, "ӘәҒғҚқҢңӨөҰұҮүҺһІіЁё", "ААГГККННООУУУУHhИИЕЕ"))
    q = select(TelegramChat).where(~linked, or_(*(title.like(f"%{w[:max(4, len(w) - 1)]}%") for w in words)))
    chats = (await ctx.db.execute(q.order_by(TelegramChat.updated_at.desc()).limit(SECTION_ROWS))).scalars().all()
    return {"rows": [row(chat=ctx.pseudo.scrub(c.title or "без названия"), chat_id=str(c.id), updated_at=c.updated_at)
                     for c in chats],
            "about": "чаты без привязки к ученику, где в названии есть имя этого сотрудника"}


# ---------------------------------------------------------------- describe_data
class DescribeDataParams(BaseModel):
    subject: str = Field("", description="Метрика (students, payments…), view (students, applications…) или пусто — "
                                         "список метрик")


@tool("describe_data",
      "Справка о данных: какие метрики есть, какие у метрики разрезы и допустимые значения фильтров, какие колонки "
      "у таблицы. Вызывайте, если не уверены в названии фильтра/значения или результат пустой.",
      DescribeDataParams, status_text="Смотрю устройство данных…")
async def describe_data(ctx: ToolContext, p: DescribeDataParams) -> ToolResult:
    from app.services.assistant import semantic

    subject = (p.subject or "").strip()
    metrics = {m.key: m for m in semantic.allowed_metrics(ctx.grants)}
    from app.services.assistant.service import visible_views

    if subject and subject not in metrics and (subject in semantic.metrics() or (
            subject not in visible_views(ctx.grants, ctx.user) and any(v.name == subject for v in _views()))):
        raise ToolError(f"У роли пользователя нет доступа к данным «{subject}». Не ищи обходной путь — прямо "
                        "скажи пользователю, что эти данные ему недоступны.")
    if not subject:
        return ToolResult(rows=[row(metric=m.key, title=m.title, about=m.description) for m in metrics.values()],
                          total_rows=len(metrics))
    if subject in metrics:
        m = metrics[subject]
        rows = [row(dimension=d.key, title=d.title, values=list(d.values) if d.values else None, hint=d.hint or None)
                for d in m.dimensions]
        res = ToolResult(rows=rows, total_rows=len(rows))
        res.extra["aggregates"] = {k: v[1] for k, v in m.aggregates.items()}
        if m.time_column:
            res.extra["period"] = m.time_title
        return res
    sub = await _sub(ctx, "describe_table", view=subject)
    if "error" in sub or "unavailable" in sub:
        raise ToolError(f"Нет метрики или таблицы «{subject}». Метрики: {', '.join(metrics)}")
    return ToolResult(rows=sub["rows"], total_rows=sub.get("total_rows", len(sub["rows"])))


def _views():
    from app.services.assistant.views import VIEWS

    return VIEWS


# ---------------------------------------------------------------- search_text
class SearchTextParams(BaseModel):
    query: str = Field(description="Что искать (слова, тема)")
    where: Literal["all", "knowledge", "meetings", "notes", "telegram"] = Field(
        "all", description="knowledge — как сделать в платформе (справка по разделам и кнопкам) и база знаний "
                           "(регламенты, пакеты, стипендии); meetings — транскрипты "
                           "встреч; notes — конспекты; telegram — сообщения в чатах")
    student: str | None = Field(None, description="Только про этого ученика (метка)")
    limit: int = 10


@tool("search_text",
      "Поиск по текстам: база знаний и регламенты (как что сделать в платформе), транскрипты и конспекты встреч, "
      "сообщения в Telegram (если доступны роли).",
      SearchTextParams, status_text="Ищу в текстах…")
async def search_text(ctx: ToolContext, p: SearchTextParams) -> ToolResult:
    limit = clamp_limit(min(p.limit, 15))
    parts: dict[str, dict] = {}
    if p.where in ("all", "knowledge") and not p.student:
        # Справка «где что в платформе» (из интерфейса) — для вопросов «как сделать…».
        from app.services.assistant import platform_help

        found_help = platform_help.search(p.query)
        if found_help:
            parts["platform_help"] = {"rows": [{"text": h["text"]} for h in found_help], "total_rows": len(found_help),
                                      "about": "справка по интерфейсу платформы: называй только эти разделы и кнопки"}
        parts["knowledge"] = await _sub(ctx, "search_knowledge", query=p.query, limit=3)
    if p.where in ("all", "meetings"):
        parts["meetings"] = await _sub(ctx, "search_transcripts", query=p.query, student=p.student, limit=limit)
    if p.where in ("all", "notes"):
        parts["notes"] = await _sub(ctx, "get_note", query=p.query, student=p.student, limit=3)
    if p.where in ("all", "telegram"):
        parts["telegram"] = await _sub(ctx, "search_telegram", query=p.query, student=p.student, limit=limit)
    found = {k: v for k, v in parts.items() if v.get("rows")}
    if not found:
        reasons = "; ".join(f"{k}: {v.get('unavailable') or v.get('error') or 'ничего'}" for k, v in parts.items())
        # Пусто — не ошибка. Один раз можно попробовать синонимы, потом — честно ответить, что не нашлось.
        ctx.search_misses += 1
        tail = ("Можно один раз попробовать синонимы." if ctx.search_misses < 2 else
                "Больше не ищи: ответь пользователю, что в базе знаний/текстах этого нет, и подскажи раздел платформы.")
        return ToolResult(rows=[], total_rows=0, note=f"По «{p.query}» ничего не найдено ({reasons}). {tail}")
    res = ToolResult(rows=[], total_rows=sum(v.get("total_rows", len(v["rows"])) for v in found.values()))
    res.extra["sections"] = found
    return res
