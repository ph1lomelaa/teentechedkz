"""Кто чей ученик, какой у ученика статус и страна — по правилам общей базы.

Этими функциями пользуются экран «Ученики» (endpoints/students.py), ассистент
(query_metric) и MCP. Своя копия правила в любом из них означает, что экран и
ассистент назовут разные числа, — так и было с МЗК до 04.12.2026.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import Application
from app.models.mentor_assignment import MentorAssignment, MentorRole
from app.models.student import Student
from app.services.platform_query.team import active_member
from app.services.student_countries import application_country_expr, canonical_country


def team_students(user_ids: Iterable[uuid.UUID] = (), roles: Iterable[MentorRole] = ()):
    """SELECT student_id: ученики, у которых человек в команде (роль — по желанию)."""
    user_ids, roles = list(user_ids), list(roles)
    query = select(MentorAssignment.student_id).where(active_member())
    if user_ids:
        query = query.where(MentorAssignment.mentor_id.in_(user_ids))
    if roles:
        query = query.where(MentorAssignment.role.in_(roles))
    return query


def responsible_condition(people, user_ids: Iterable[uuid.UUID] = (), roles: Iterable[MentorRole] = (),
                          names: Iterable[str] = ()):
    """Фильтр «Ответственный» общей базы.

    Команда ученика (активные назначения с человеком). Без роли сюда же входят ученики,
    связанные с человеком в Notion подтверждённой связью, и ученики по имени из Notion.
    """
    user_ids, roles, names = list(user_ids), list(roles), list(names)
    by_person = team_students(user_ids, roles)
    if names and roles and not user_ids:
        by_person = by_person.where(false())
    named_ids: set[uuid.UUID] = set()
    if not roles:  # роли из свободного текста Notion — не доказательство роли в команде
        for user_id in user_ids:
            named_ids.update(people.linked_user_students.get(user_id, set()))
        for name in names:
            named_ids.update(people.mentor_students.get(name, set()))
            named_ids.update(people.manager_students.get(name, set()))
    return or_(Student.id.in_(by_person), Student.id.in_(named_ids))


def country_students(countries: Iterable[str], primary_only: bool = False):
    """SELECT student_id: ученики с заявкой в любую из стран (каноническое название)."""
    wanted = {canonical_country(c) for c in countries if str(c).strip()}
    query = select(Application.student_id).where(application_country_expr().in_(wanted))
    if primary_only:
        query = query.where(Application.is_primary == True)  # noqa: E712
    return query


async def responsible_student_ids(db: AsyncSession, user_ids: Iterable[uuid.UUID],
                                  roles: Iterable[MentorRole] = ()) -> set[uuid.UUID]:
    """Ученики человека — ровно те, что найдёт фильтр «Ответственный» общей базы (архив — отдельным фильтром)."""
    from app.services.people_facets import build_people_index

    people = await build_people_index(db)
    rows = await db.execute(select(Student.id).where(responsible_condition(people, user_ids, roles)))
    return set(rows.scalars())


async def status_by_student(db: AsyncSession, student_ids: Iterable[uuid.UUID] | None = None) -> dict[uuid.UUID, str]:
    """Статус работы ученика, как в колонке «Статус» общей базы (Notion → иначе договор)."""
    from app.services.student_work_status import load_work_statuses

    ids = None if student_ids is None else list(student_ids)
    statuses = await load_work_statuses(db, ids)
    return {sid: item["pipeline_status"] for sid, item in statuses.items()}
