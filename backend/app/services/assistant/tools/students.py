"""Ученики: поиск, подсчёт с фильтрами, сводка карточки."""
from __future__ import annotations

import uuid
from typing import Literal

from app.core.permissions import Action
from pydantic import BaseModel, Field
from sqlalchemy import String, and_, cast, exists, func, select

from app.models.application import Application
from app.models.contract import Contract
from app.models.mentor_assignment import MentorAssignment
from app.services.platform_query.team import active_member
from app.models.roadmap import Roadmap
from app.models.student import Student
from app.models.user import User, UserRole
from app.services.assistant.registry import ToolContext, ToolError, ToolResult, tool
from app.services.assistant.scope import apply_scope
from app.services.assistant.tools.common import (
    clamp_limit, clip, resolve_student, result, row, staff_names, staff_ref, student_ref,
)


async def resolve_staff(ctx: ToolContext, ref: str | None) -> User | None:
    if not ref:
        return None
    text = str(ref).strip()
    # «я», «мои ученики» — сам пользователь (модель передаёт это как значение фильтра).
    if text.lower() in {"я", "меня", "мне", "мной", "мой", "мои", "моих", "me", "self", "current_user", "текущий пользователь"}:
        return ctx.user
    entry = ctx.pseudo.entries.get(text)
    if entry and entry.get("kind") == "staff" and entry.get("id"):
        text = entry["id"]
    try:
        user = await ctx.db.get(User, uuid.UUID(text))
        if user and user.role != UserRole.student:
            return user
    except ValueError:
        pass
    name = ctx.pseudo.restore(text)
    # Общий матчер сущностей: падежи, казахские буквы, имя/фамилия/отчество в любом порядке.
    from app.services.assistant.entities import build_index

    # Точное ФИО («Дана Демо») — сразу он, даже если часть слов служебная или есть тёзки.
    exact = (await ctx.db.execute(select(User).where(
        func.lower(User.name) == name.lower(), User.role != UserRole.student))).scalars().all()
    if len(exact) == 1:
        return exact[0]
    index = await build_index(ctx.db, [], include_inactive_staff=True)
    matched = index.match(name, kinds={"staff"})
    found = [u for u in [await ctx.db.get(User, c.id) for c in matched[:5]] if u]
    if not found:
        found = list((await ctx.db.execute(
            select(User).where(User.name.ilike(f"%{name}%"), User.role != UserRole.student).limit(5)
        )).scalars().all())
    if len(found) > 1:
        active = [u for u in found if u.is_active]
        found = active or found
    if not found:
        raise ToolError("Сотрудник не найден")
    if len(found) > 1:
        from app.services.assistant.entities import staff_subtitle

        labels = "; ".join(f"{staff_ref(ctx, u)} ({staff_subtitle(u)})" for u in found)
        raise ToolError(f"Подходят несколько сотрудников: {labels}. Уточните.")
    return found[0]


class SearchStudentsParams(BaseModel):
    query: str = Field(description="Часть ФИО или метка из вопроса (N1)")
    include_archived: bool = False
    limit: int = 10


@tool("search_students",
      "Найти учеников по имени. Возвращает метки учеников (S1…), год поступления, статус договора.",
      SearchStudentsParams, permission=("students", Action.view), status_text="Ищу учеников…")
async def search_students(ctx: ToolContext, p: SearchStudentsParams) -> ToolResult:
    name = ctx.pseudo.restore(p.query).strip()
    if len(name) < 2:
        raise ToolError("Слишком короткий запрос")
    from sqlalchemy import and_

    from app.services.assistant.tools.common import _word_forms, _words

    sim = func.similarity(Student.full_name, name)
    cond = Student.full_name.ilike(f"%{name}%") | (sim > 0.3)
    # Имя в падеже («чат Оспанова», «с Нурлановой») — ещё и по основам слов.
    stems = [min(_word_forms(w), key=len) for w in _words(name)]
    if stems:
        cond = cond | and_(*(Student.full_name.ilike(f"%{st}%") for st in stems))
    base = select(Student).where(cond)
    if not p.include_archived:
        base = base.where(Student.is_archived == False)  # noqa: E712
    base = apply_scope(base, Student.id, ctx.scope)
    total = (await ctx.db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
    students = list((await ctx.db.execute(base.order_by(sim.desc()).limit(clamp_limit(p.limit)))).scalars().all())
    # Есть точные совпадения слов («Оспанов» = Оспанов Ержан, а не «Оспанова») — показываем только их.
    from app.services.assistant.tools.common import _name_matches

    exact = [st for st in students if _name_matches(name, st.full_name)]
    if exact and len(exact) < len(students):
        students, total = exact, len(exact)
    statuses = await _pipeline_statuses(ctx, [s.id for s in students])
    rows = [row(student=student_ref(ctx, s), student_id=s.id, intake_year=s.intake_year,
                intake_season=s.intake_season, degree_level=s.degree_level, city=s.city,
                pipeline_status=statuses.get(s.id), archived=s.is_archived or None) for s in students]
    return result(rows, total)


async def _pipeline_statuses(ctx: ToolContext, ids: list) -> dict:
    if not ids:
        return {}
    rows = (await ctx.db.execute(
        select(Contract.student_id, Contract.pipeline_status).where(Contract.student_id.in_(ids))
        .order_by(Contract.created_at)
    )).all()
    return {r.student_id: r.pipeline_status.value for r in rows}


class CountStudentsParams(BaseModel):
    intake_year: int | None = Field(None, description="Год поступления, например 2027")
    intake_season: Literal["fall", "spring"] | None = None
    degree_level: Literal["undergraduate", "masters", "foundation", "found_ug"] | None = None
    pipeline_status: str | None = Field(None, description="Статус договора: active_work, on_visa, paused, completed_admitted, refund, unpaid, problem…")
    country: str | None = Field(None, description="Страна поступления (по роадмапу или подаче), по-русски или по-английски")
    mentor: str | None = Field(None, description="Ментор: метка U1, id или имя")
    mzk_manager: str | None = Field(None, description="МЗК: метка, id или имя")
    include_archived: bool = False
    group_by: Literal["intake_year", "pipeline_status", "degree_level", "country", "mentor", "city"] | None = None


@tool("count_students",
      "Посчитать учеников по фильтрам; с group_by — разбивка. Для любых «сколько учеников…» используй его "
      "или run_sql с COUNT, никогда не считай строки списка.",
      CountStudentsParams, permission=("students", Action.view), status_text="Считаю учеников…")
async def count_students(ctx: ToolContext, p: CountStudentsParams) -> ToolResult:
    conds = []
    if not p.include_archived:
        conds.append(Student.is_archived == False)  # noqa: E712
    if p.intake_year:
        conds.append(Student.intake_year == p.intake_year)
    if p.intake_season:
        conds.append(Student.intake_season == p.intake_season)
    if p.degree_level:
        conds.append(Student.degree_level == p.degree_level)
    if p.pipeline_status:
        conds.append(exists().where(Contract.student_id == Student.id,
                                    cast(Contract.pipeline_status, String) == p.pipeline_status))
    if p.country:
        c = f"%{p.country.strip()}%"
        conds.append(exists().where(Roadmap.student_id == Student.id, Roadmap.country_name.ilike(c))
                     | exists().where(Application.student_id == Student.id, Application.country.ilike(c)))
    if p.mentor:
        mentor = await resolve_staff(ctx, p.mentor)
        conds.append(exists().where(MentorAssignment.student_id == Student.id,
                                    MentorAssignment.mentor_id == mentor.id, active_member()))
    if p.mzk_manager:
        # МЗК — из команды ученика, как фильтр «Ответственный» в общей базе.
        mzk = await resolve_staff(ctx, p.mzk_manager)
        conds.append(exists().where(MentorAssignment.student_id == Student.id, MentorAssignment.role == "mzk",
                                    MentorAssignment.mentor_id == mzk.id, active_member()))

    if not p.group_by:
        q = apply_scope(select(func.count(Student.id)).where(and_(*conds)), Student.id, ctx.scope)
        n = (await ctx.db.execute(q)).scalar() or 0
        return result([{"count": n}], 1)

    if p.group_by in ("intake_year", "degree_level", "city"):
        key = getattr(Student, p.group_by)
        q = select(key.label("key"), func.count(Student.id).label("count")).where(and_(*conds))
    elif p.group_by == "pipeline_status":
        key = Contract.pipeline_status
        q = (select(key.label("key"), func.count(func.distinct(Student.id)).label("count"))
             .join(Contract, Contract.student_id == Student.id).where(and_(*conds)))
    elif p.group_by == "country":
        key = Roadmap.country_name
        q = (select(key.label("key"), func.count(func.distinct(Student.id)).label("count"))
             .join(Roadmap, and_(Roadmap.student_id == Student.id, Roadmap.status == "active")).where(and_(*conds)))
    else:
        key = MentorAssignment.mentor_id
        q = (select(key.label("key"), func.count(func.distinct(Student.id)).label("count"))
             .join(MentorAssignment, and_(MentorAssignment.student_id == Student.id,
                                          active_member(), MentorAssignment.role == "lead"))
             .where(and_(*conds)))
    q = apply_scope(q, Student.id, ctx.scope).group_by(key).order_by(func.count(Student.id).desc())
    groups = (await ctx.db.execute(q)).all()
    names = await staff_names(ctx, {g.key for g in groups}) if p.group_by == "mentor" else {}
    rows = []
    for g in groups:
        key_value = staff_ref(ctx, user_id=g.key, name=names.get(g.key)) if p.group_by == "mentor" else g.key
        rows.append(row(**{p.group_by: key_value if key_value is not None else "не указано", "count": g.count}))
    note = "Ментор — ведущий (lead) по активному назначению." if p.group_by == "mentor" else None
    return result(rows, len(rows), note=note)


class StudentParams(BaseModel):
    student: str = Field(description="Ученик: метка S1, id или имя")


@tool("get_student_profile",
      "Сводка карточки ученика: учёба, поступление, договор, команда, роадмап, ближайшие события.",
      StudentParams, permission=("students", Action.view), status_text="Открываю карточку ученика…")
async def get_student_profile(ctx: ToolContext, p: StudentParams) -> ToolResult:
    s = await resolve_student(ctx, p.student)
    contract = (await ctx.db.execute(
        select(Contract).where(Contract.student_id == s.id).order_by(Contract.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    team = list((await ctx.db.execute(
        select(MentorAssignment).where(MentorAssignment.student_id == s.id, active_member())
    )).scalars().all())
    # МЗК — из команды; договор — запасной источник (как карточка в CRM, endpoints/students.py).
    mzk_id = next((a.mentor_id for a in team if getattr(a.role, "value", a.role) == "mzk"), None) \
        or (contract.mzk_manager_id if contract else None)
    names = await staff_names(ctx, {a.mentor_id for a in team} | ({mzk_id} if mzk_id else set()))
    roadmap = (await ctx.db.execute(
        select(Roadmap).where(Roadmap.student_id == s.id, Roadmap.status == "active").limit(1)
    )).scalar_one_or_none()
    profile = row(
        student=student_ref(ctx, s), student_id=s.id, link=f"/workspace/students/{s.id}",
        intake_year=s.intake_year, intake_season=s.intake_season, degree_level=s.degree_level,
        city=s.city, age=s.age, specialty=clip(ctx.pseudo.scrub(s.specialty), 300),
        group_direction=clip(s.group_direction, 200), gpa=s.gpa, budget_per_year=s.budget_per_year,
        achievements=clip(ctx.pseudo.scrub(s.achievements_text), 600), archived=s.is_archived or None,
        has_portal=s.user_id is not None, telegram_linked=s.telegram_linked_at is not None,
        pipeline_status=contract.pipeline_status if contract else None,
        contract_number=contract.number if contract else None,
        mzk_manager=staff_ref(ctx, user_id=mzk_id, name=names.get(mzk_id)) if mzk_id else None,
        roadmap=f"{roadmap.country_name or ''} {roadmap.degree} {roadmap.year}".strip() if roadmap else None,
    )
    profile["team"] = [row(role=a.role, mentor=staff_ref(ctx, user_id=a.mentor_id, name=names.get(a.mentor_id)),
                           country=a.country_scope) for a in team if a.mentor_id]
    return result([profile], 1, sources=[{"type": "student", "id": str(s.id)}])
