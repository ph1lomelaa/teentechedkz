"""Роадмапы и задачи: прогресс, просрочки, ждущие проверки."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select

from app.core.permissions import Action
from app.models.roadmap import Roadmap, RoadmapTask, Stage
from app.models.student import Student
from app.models.student_task import StudentTask
from app.services.assistant.registry import ToolContext, ToolResult, tool
from app.services.assistant.scope import apply_scope
from app.services.assistant.tools.common import (
    clamp_limit, clip, resolve_student, result, row, staff_names, staff_ref, student_ref, today,
)
from app.services.assistant.tools.students import resolve_staff

_CLOSED_TASK = ("done", "accepted", "cancelled")


class ProgressParams(BaseModel):
    student: str = Field(description="Ученик: метка S1, id или имя")


@tool("student_roadmap_progress",
      "Прогресс роадмапа ученика: этапы, сколько задач сделано/в работе/просрочено, ближайшие сроки.",
      ProgressParams, permission=("roadmaps", Action.view), source="roadmap", status_text="Смотрю роадмап…")
async def student_roadmap_progress(ctx: ToolContext, p: ProgressParams) -> ToolResult:
    s = await resolve_student(ctx, p.student)
    roadmap = (await ctx.db.execute(
        select(Roadmap).where(Roadmap.student_id == s.id).order_by((Roadmap.status == "active").desc(),
                                                                   Roadmap.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if not roadmap:
        return result([], 0, note="У ученика нет роадмапа")
    d = today()
    stats = (await ctx.db.execute(
        select(
            Stage.id, Stage.name, Stage.position, Stage.status,
            func.count(RoadmapTask.id).label("total"),
            func.count(case((RoadmapTask.status == "done", 1))).label("done"),
            func.count(case((RoadmapTask.status == "in_progress", 1))).label("in_progress"),
            func.count(case((and_(RoadmapTask.status != "done", RoadmapTask.due_date < d), 1))).label("overdue"),
            func.min(case((RoadmapTask.status != "done", RoadmapTask.due_date))).label("next_due"),
        )
        .outerjoin(RoadmapTask, and_(RoadmapTask.stage_id == Stage.id, RoadmapTask.deleted_at.is_(None),
                                     RoadmapTask.audience == "applicant"))
        .where(Stage.roadmap_id == roadmap.id)
        .group_by(Stage.id).order_by(Stage.position)
    )).all()
    out = [row(stage=st.name, status=st.status, tasks_total=st.total, done=st.done,
               in_progress=st.in_progress, overdue=st.overdue, next_due=st.next_due) for st in stats]
    note = (f"Роадмап: {roadmap.country_name or ''} {roadmap.degree} {roadmap.year}, статус {roadmap.status.value}. "
            f"Ученик {student_ref(ctx, s)}. Считаются задачи ученика (audience=applicant).")
    return result(out, len(out), note=note, sources=[{"type": "roadmap", "id": str(roadmap.id)}])


class OverdueParams(BaseModel):
    kind: Literal["all", "student_tasks", "roadmap_tasks"] = "all"
    mentor: str | None = Field(None, description="Только задачи этого исполнителя/ментора")
    student: str | None = None
    count_only: bool = False
    limit: int = 30


@tool("overdue_tasks",
      "Просроченные задачи: срок прошёл, задача не закрыта. Можно по ментору или ученику; count_only — только числа.",
      OverdueParams, permission=("tasks", Action.view), source="task", status_text="Ищу просроченные задачи…")
async def overdue_tasks(ctx: ToolContext, p: OverdueParams) -> ToolResult:
    d = today()
    mentor = await resolve_staff(ctx, p.mentor) if p.mentor else None
    student = await resolve_student(ctx, p.student, required=False)
    rows: list[dict] = []
    totals = {}

    if p.kind in ("all", "student_tasks"):
        q = (select(StudentTask, Student).outerjoin(Student, Student.id == StudentTask.student_id)
             .where(StudentTask.status.notin_(_CLOSED_TASK),
                    or_(StudentTask.due_date < d, StudentTask.status == "overdue")))
        q = _scoped_tasks(ctx, q)
        if mentor:
            q = q.where(StudentTask.assignee_id == mentor.id)
        if student:
            q = q.where(StudentTask.student_id == student.id)
        totals["student_tasks"] = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
        if not p.count_only:
            items = (await ctx.db.execute(q.order_by(StudentTask.due_date).limit(clamp_limit(p.limit)))).all()
            names = await staff_names(ctx, {t.assignee_id for t, _ in items})
            rows += [row(kind="задача", task_id=t.id, student=student_ref(ctx, s) if s else None,
                         task=clip(ctx.pseudo.scrub(t.task_text), 200), status=t.status, due_date=t.due_date,
                         days_overdue=(d - t.due_date).days if t.due_date else None,
                         assignee=staff_ref(ctx, user_id=t.assignee_id, name=names.get(t.assignee_id)) if t.assignee_id else None,
                         penalty=t.sla_penalty_color) for t, s in items]

    if p.kind in ("all", "roadmap_tasks"):
        q = (select(RoadmapTask, Student).join(Student, Student.id == RoadmapTask.student_id)
             .where(RoadmapTask.deleted_at.is_(None), RoadmapTask.status != "done", RoadmapTask.due_date < d))
        q = apply_scope(q, RoadmapTask.student_id, ctx.scope)
        if mentor:
            q = q.outerjoin(Roadmap, Roadmap.id == RoadmapTask.roadmap_id).where(
                or_(RoadmapTask.assignee_id == mentor.id, Roadmap.mentor_id == mentor.id))
        if student:
            q = q.where(RoadmapTask.student_id == student.id)
        totals["roadmap_tasks"] = (await ctx.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
        if not p.count_only:
            items = (await ctx.db.execute(q.order_by(RoadmapTask.due_date).limit(clamp_limit(p.limit)))).all()
            rows += [row(kind="задача роадмапа", task_id=t.id, student=student_ref(ctx, s), task=clip(t.title, 200),
                         status=t.status, audience=t.audience, due_date=t.due_date,
                         days_overdue=(d - t.due_date).days) for t, s in items]

    total = sum(totals.values())
    if p.count_only:
        return result([row(**totals, total=total)], 1)
    res = result(rows, total, note=f"Всего просрочено: {totals}")
    from app.services.assistant.display import restored_table

    res.display = restored_table(ctx.pseudo.restore, rows, [("student", "Ученик"), ("task", "Задача"),
                                                            ("due_date", "Срок"), ("days_overdue", "Дней просрочки"),
                                                            ("assignee", "Исполнитель")], total)
    return res


def _scoped_tasks(ctx: ToolContext, q):
    if ctx.scope is None:
        return q
    return q.where(or_(StudentTask.student_id.in_(ctx.scope or []),
                       StudentTask.assignee_id == ctx.user.id, StudentTask.created_by == ctx.user.id))


class ReviewParams(BaseModel):
    mentor: str | None = None
    limit: int = 30


@tool("tasks_pending_review",
      "Задачи, которые ученик сдал и которые ждут проверки (задачи и задачи роадмапа).",
      ReviewParams, permission=("tasks", Action.view), source="task", status_text="Смотрю задачи на проверке…")
async def tasks_pending_review(ctx: ToolContext, p: ReviewParams) -> ToolResult:
    mentor = await resolve_staff(ctx, p.mentor) if p.mentor else None
    q1 = (select(StudentTask, Student).outerjoin(Student, Student.id == StudentTask.student_id)
          .where(StudentTask.status == "submitted"))
    q1 = _scoped_tasks(ctx, q1)
    if mentor:
        q1 = q1.where(StudentTask.assignee_id == mentor.id)
    q2 = (select(RoadmapTask, Student).join(Student, Student.id == RoadmapTask.student_id)
          .where(RoadmapTask.deleted_at.is_(None), RoadmapTask.review_status == "pending"))
    q2 = apply_scope(q2, RoadmapTask.student_id, ctx.scope)
    if mentor:
        q2 = q2.outerjoin(Roadmap, Roadmap.id == RoadmapTask.roadmap_id).where(Roadmap.mentor_id == mentor.id)
    n1 = (await ctx.db.execute(select(func.count()).select_from(q1.subquery()))).scalar() or 0
    n2 = (await ctx.db.execute(select(func.count()).select_from(q2.subquery()))).scalar() or 0
    lim = clamp_limit(p.limit)
    a = (await ctx.db.execute(q1.order_by(StudentTask.submitted_at).limit(lim))).all()
    b = (await ctx.db.execute(q2.order_by(RoadmapTask.updated_at).limit(lim))).all()
    out = [row(kind="задача", task_id=t.id, student=student_ref(ctx, s) if s else None,
               task=clip(ctx.pseudo.scrub(t.task_text), 200), submitted_at=t.submitted_at) for t, s in a]
    out += [row(kind="задача роадмапа", task_id=t.id, student=student_ref(ctx, s), task=clip(t.title, 200),
                updated_at=t.updated_at) for t, s in b]
    return result(out, n1 + n2)
