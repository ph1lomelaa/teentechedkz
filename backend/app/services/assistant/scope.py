"""Какие ученики доступны пользователю в ассистенте.

Правило то же, что в кабинете сотрудника (`workspace._workspace_student_ids`):
ментор видит только своих учеников (активные назначения + договоры, где он
МЗК), остальной персонал — всех. None означает «без ограничения».

Ассистент сознательно уже карточки ученика (её ментор открывает любую, решение
02.09.2026): поиск по всей базе разом — другой масштаб доступа, чем открыть
одну карточку по ссылке.
"""
from __future__ import annotations

import uuid

from sqlalchemy import false, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.contract import Contract
from app.models.mentor_assignment import MentorAssignment
from app.models.user import User, UserRole

FULL_ACCESS_ROLES = frozenset({
    UserRole.admin, UserRole.academic_head, UserRole.mzk_manager, UserRole.finance_manager,
})


def has_full_access(user: User) -> bool:
    return user.role in FULL_ACCESS_ROLES


async def scope_student_ids(db: AsyncSession, user: User) -> list[uuid.UUID] | None:
    if has_full_access(user):
        return None
    if user.role != UserRole.mentor:
        return []
    assigned = await db.execute(
        select(MentorAssignment.student_id).where(
            MentorAssignment.mentor_id == user.id,
            MentorAssignment.is_active == True,  # noqa: E712
        )
    )
    ids = {row[0] for row in assigned.all()}
    managed = await db.execute(select(Contract.student_id).where(Contract.mzk_manager_id == user.id))
    ids.update(row[0] for row in managed.all())
    return sorted(ids)


def in_scope(scope: list[uuid.UUID] | None, student_id: uuid.UUID | None) -> bool:
    if scope is None:
        return True
    return student_id is not None and student_id in scope


def apply_scope(query, column, scope: list[uuid.UUID] | None):
    """Добавить фильтр по ученикам к SQLAlchemy-запросу."""
    if scope is None:
        return query
    if not scope:
        return query.where(false())
    return query.where(column.in_(scope))
