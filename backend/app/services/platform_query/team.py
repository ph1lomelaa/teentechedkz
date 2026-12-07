"""Команда ученика: кто действительно за него отвечает.

Правило фильтра «Ответственный» в общей базе (endpoints/students.py): активное
назначение, в котором указан человек, и это не плейсхолдер «required» (напоминание,
что назначить некого). МЗК — тоже из команды (роль mzk); договор — только запасной
источник для карточки, если в команде МЗК нет.
"""
from __future__ import annotations

from sqlalchemy import and_

from app.models.mentor_assignment import MentorAssignment


def active_member():
    """Условие SQLAlchemy: назначение — действующий участник команды."""
    return and_(MentorAssignment.is_active == True,  # noqa: E712
                MentorAssignment.assignment_status != "required",
                MentorAssignment.mentor_id.is_not(None))


def active_member_sql(alias: str) -> str:
    """То же правило текстом — для SQL ассистента (semantic.py)."""
    return (f"{alias}.is_active AND {alias}.assignment_status <> 'required' "
            f"AND {alias}.mentor_id IS NOT NULL")
