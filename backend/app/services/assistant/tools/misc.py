"""Поступление, портфолио, команда, регламенты, конфиденциальные заметки."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select

from app.core.encryption import decrypt
from app.core.permissions import Action
from app.models.activity import Activity, ActivityIntake, StudentActivity
from app.models.application import Application
from app.models.confidential_note import ConfidentialNote, student_note_visible_to_role
from app.models.knowledge_article import KnowledgeArticle
from app.models.mentor_assignment import MentorAssignment
from app.models.student import Student
from app.models.student_task import StudentTask
from app.models.student_university import StudentUniversity
from app.models.university import University
from app.models.user import User, UserRole
from app.services.assistant.registry import ToolContext, ToolResult, tool
from app.services.assistant.scope import apply_scope
from app.services.assistant.tools.common import (
    clamp_limit, clip, resolve_student, result, row, staff_ref, student_ref, today,
)


class StudentRef(BaseModel):
    student: str = Field(description="Ученик: метка S1, id или имя")


@tool("student_applications", "Подачи ученика в вузы: страна, вуз, программа, дедлайн, статус подачи и визы.",
      StudentRef, permission=("applications", Action.view), source="application", status_text="Смотрю подачи…")
async def student_applications(ctx: ToolContext, p: StudentRef) -> ToolResult:
    s = await resolve_student(ctx, p.student)
    apps = list((await ctx.db.execute(
        select(Application).where(Application.student_id == s.id).order_by(Application.deadline.nulls_last())
    )).scalars().all())
    rows = [row(student=student_ref(ctx, s), country=a.country, university=a.university, program=a.program,
                deadline=a.deadline, submission_status=a.submission_status, visa_status=a.visa_status,
                primary=a.is_primary or None, scholarship=a.scholarship_target or None) for a in apps]
    return result(rows, len(rows))


@tool("student_universities", "Список вузов ученика (шортлист) с приоритетом и заметкой.",
      StudentRef, permission=("applications", Action.view), source="student_university",
      status_text="Смотрю список вузов…")
async def student_universities(ctx: ToolContext, p: StudentRef) -> ToolResult:
    s = await resolve_student(ctx, p.student)
    items = (await ctx.db.execute(
        select(StudentUniversity, University).join(University, University.id == StudentUniversity.university_id)
        .where(StudentUniversity.student_id == s.id).order_by(StudentUniversity.priority.nulls_last())
    )).all()
    rows = [row(university=u.name, country=u.country_name, city=u.city, priority=su.priority,
                note=clip(ctx.pseudo.scrub(su.note), 300), added_by=su.added_by_role) for su, u in items]
    return result(rows, len(rows))


class ActivitiesParams(BaseModel):
    student: str | None = None
    status: str | None = Field(None, description="Статус участия, например in_progress, done")
    limit: int = 30


@tool("portfolio_activities", "Активности портфолио учеников: что выбрано, статус, цель, результат, проверка.",
      ActivitiesParams, permission=("students", Action.view), source="student_activity",
      status_text="Смотрю портфолио…")
async def portfolio_activities(ctx: ToolContext, p: ActivitiesParams) -> ToolResult:
    q = (select(StudentActivity, Activity, Student)
         .join(ActivityIntake, ActivityIntake.id == StudentActivity.intake_id)
         .join(Activity, Activity.id == ActivityIntake.activity_id)
         .join(Student, Student.id == StudentActivity.student_id))
    q = apply_scope(q, StudentActivity.student_id, ctx.scope)
    s = await resolve_student(ctx, p.student, required=False)
    if s:
        q = q.where(StudentActivity.student_id == s.id)
    if p.status:
        q = q.where(StudentActivity.status == p.status)
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    items = (await ctx.db.execute(q.order_by(StudentActivity.created_at.desc()).limit(clamp_limit(p.limit)))).all()
    rows = [row(student=student_ref(ctx, st), activity=a.title, direction=a.direction, status=sa.status,
                decision=sa.decision, goal=clip(sa.goal, 200), deadline=sa.personal_deadline,
                result=clip(ctx.pseudo.scrub(sa.result_text), 300), review=sa.result_review_status)
            for sa, a, st in items]
    return result(rows, total)


class MentorLoadParams(BaseModel):
    mentor: str | None = Field(None, description="Один ментор; пусто — все")
    role: str | None = Field(None, description="Роль в команде: lead, ielts, sat, portfolio, visa, mzk…")
    limit: int = 50


@tool("mentor_load",
      "Нагрузка менторов: сколько активных учеников, сколько открытых и просроченных задач.",
      MentorLoadParams, permission=("users", Action.view), source="mentor", status_text="Считаю нагрузку…")
async def mentor_load(ctx: ToolContext, p: MentorLoadParams) -> ToolResult:
    from app.services.assistant.tools.students import resolve_staff

    d = today()
    ma = (select(MentorAssignment.mentor_id, func.count(func.distinct(MentorAssignment.student_id)).label("students"))
          .join(Student, Student.id == MentorAssignment.student_id)
          .where(MentorAssignment.is_active == True, Student.is_archived == False))  # noqa: E712
    if p.role:
        ma = ma.where(MentorAssignment.role == p.role)
    ma = apply_scope(ma, MentorAssignment.student_id, ctx.scope).group_by(MentorAssignment.mentor_id).subquery()
    tasks = (select(StudentTask.assignee_id,
                    func.count().label("open_tasks"),
                    func.count(case((or_(StudentTask.due_date < d, StudentTask.status == "overdue"), 1))).label("overdue"))
             .where(StudentTask.status.notin_(("done", "accepted", "cancelled")))
             .group_by(StudentTask.assignee_id).subquery())
    q = (select(User, func.coalesce(ma.c.students, 0), func.coalesce(tasks.c.open_tasks, 0),
                func.coalesce(tasks.c.overdue, 0))
         .outerjoin(ma, ma.c.mentor_id == User.id).outerjoin(tasks, tasks.c.assignee_id == User.id)
         .where(User.is_active == True, User.role.in_((UserRole.mentor, UserRole.mzk_manager)),  # noqa: E712
                or_(ma.c.students > 0, tasks.c.open_tasks > 0)))
    if p.mentor:
        m = await resolve_staff(ctx, p.mentor)
        q = q.where(User.id == m.id)
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    items = (await ctx.db.execute(q.order_by(func.coalesce(ma.c.students, 0).desc()).limit(clamp_limit(p.limit)))).all()
    rows = [row(mentor=staff_ref(ctx, u), role=u.role, students=n, open_tasks=o, overdue_tasks=ov)
            for u, n, o, ov in items]
    return result(rows, total)


class StaffParams(BaseModel):
    role: Literal["admin", "mzk_manager", "academic_head", "finance_manager", "mentor"] | None = None
    active_only: bool = True
    limit: int = 50


@tool("list_staff", "Сотрудники платформы: имя, роль, специализации, последний вход.",
      StaffParams, permission=("users", Action.view), source="user", status_text="Смотрю команду…")
async def list_staff(ctx: ToolContext, p: StaffParams) -> ToolResult:
    q = select(User).where(User.role != UserRole.student)
    if p.role:
        q = q.where(User.role == p.role)
    if p.active_only:
        q = q.where(User.is_active == True)  # noqa: E712
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    users = (await ctx.db.execute(q.order_by(User.role, User.name).limit(clamp_limit(p.limit)))).scalars().all()
    rows = [row(staff=staff_ref(ctx, u), user_id=u.id, role=u.role, specialties=", ".join(u.mentor_specialties or []),
                last_login_at=u.last_login_at, active=u.is_active) for u in users]
    return result(rows, total)


_TAGS = re.compile(r"<[^>]+>")


class KnowledgeParams(BaseModel):
    query: str = Field(description="Что найти в регламентах и базе знаний")
    limit: int = 3


@tool("search_knowledge",
      "Поиск по базе знаний и регламентам компании (как устроены процессы, правила, инструкции).",
      KnowledgeParams, permission=("knowledge", Action.view), source="knowledge_article",
      status_text="Ищу в базе знаний…")
async def search_knowledge(ctx: ToolContext, p: KnowledgeParams) -> ToolResult:
    needle = ctx.pseudo.restore(p.query).strip()
    words = [w for w in re.findall(r"\w{4,}", needle.lower())][:6] or [needle]
    score = sum(case((KnowledgeArticle.title.ilike(f"%{w}%"), 3), else_=0)
                + case((KnowledgeArticle.body_html.ilike(f"%{w}%"), 1), else_=0) for w in words)
    q = select(KnowledgeArticle, score.label("score")).where(score > 0)
    total = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    items = (await ctx.db.execute(q.order_by(score.desc()).limit(max(1, min(p.limit, 5))))).all()
    rows = [row(article_id=a.id, title=a.title, category=a.category, url=a.source_notion_url,
                text=clip(ctx.pseudo.scrub(_TAGS.sub(" ", a.body_html)), 5000)) for a, _ in items]
    return result(rows, total, sources=[{"type": "knowledge_article", "id": str(a.id)} for a, _ in items])


@tool("get_confidential_notes",
      "Конфиденциальные заметки об ученике (видимость — по правилу платформы для роли пользователя).",
      StudentRef, permission=("confidential_notes", Action.manage), source="confidential_note",
      status_text="Открываю заметки…")
async def get_confidential_notes(ctx: ToolContext, p: StudentRef) -> ToolResult:
    s = await resolve_student(ctx, p.student)
    notes = (await ctx.db.execute(
        select(ConfidentialNote).where(ConfidentialNote.student_id == s.id).order_by(ConfidentialNote.created_at.desc())
    )).scalars().all()
    visible = [n for n in notes if student_note_visible_to_role(n.visible_to_role, ctx.user.role)]
    rows = []
    for n in visible[:20]:
        try:
            body = decrypt(n.note_text_encrypted) if n.note_text_encrypted else ""
        except Exception:
            body = "[не удалось расшифровать]"
        rows.append(row(note_id=n.id, created_at=n.created_at, visibility=n.visible_to_role,
                        text=clip(ctx.pseudo.scrub(body), 2000)))
    return result(rows, len(visible), sources=[{"type": "confidential_note", "id": str(n.id)} for n in visible[:20]])
