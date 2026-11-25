"""Roadmap API — templates (staff-authored) and live per-student roadmaps.

Access model:
- Templates: admin / mzk_manager only.
- Assign / create / edit structure of a live roadmap: staff (admin, mzk_manager,
  mentor-in-scope).
- The owning student: views the roadmap; CLAIMS task completion via the dedicated
  /portal/tasks/{id}/complete endpoints (review_status axis, никогда не пишет в
  status напрямую) and toggles own subtasks (is_done only). status='done' всегда
  означает «подтверждено ментором» (см. TaskReviewStatus в models/roadmap.py).
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import log_change
from app.core.config import settings
from app.core.database import get_db
from app.core.deps import CurrentUser
from app.core.permissions import Action, require_access
from app.services.activity_tasks import validate_activity_task
from app.services import learner_tasks as learner_service
from app.services import background_jobs
from app.services.country_flags import attach_flags
from app.services.mentor_scope import ensure_assignment_exists, primary_mentor_id, require_student_access
from app.services.notify import dismiss_unread, has_unread, notify, push_notification, push_ws
from app.services.questionnaire_seed import seed_questionnaire_for_task
from app.services.roadmap_rules import (
    task_visible_to_student,
)
from app.models.student import Student
from app.models.mentor_assignment import MentorAssignment
from app.models.user import User, UserRole
from app.models.roadmap import (
    RoadmapTemplate, TemplateStage, TemplateTask, TemplateSubtask,
    Roadmap, Stage, RoadmapTask, RoadmapSubtask, RoadmapStatus,
    RoadmapItemStatus, TaskAudience, TaskReviewStatus,
)
from app.schemas.roadmap import (
    TemplateCreate, TemplateMetaUpdate, TemplateSave, StructureIn, AssignRequest,
    TemplateOut, TemplateListItem, RoadmapOut, TaskFlatOut, RoadmapSubtaskOut,
    TaskCreate, TaskUpdate, SubtaskCreate, SubtaskUpdate, StageUpdate,
    TaskReviewIn, TaskClaimOut, ClaimProgressOut,
)

router = APIRouter(tags=["roadmap"])

_FORBIDDEN = HTTPException(status_code=403, detail="Access denied", headers={"X-Error-Code": "FORBIDDEN"})
_NOT_FOUND = HTTPException(status_code=404, detail="Не найдено")


class NotionRoadmapImportRequest(BaseModel):
    dry_run: bool = False
    discover_only: bool = False
    skip_subtasks: bool = False
    only: str | None = None


_IMPORT_JOB_KIND = "roadmap_import"


def _deadline_from_offset(base_date: date, offset_days: int | None) -> date | None:
    return base_date + timedelta(days=offset_days) if offset_days is not None else None


# --------------------------------------------------------------------------
# Permission helpers
# --------------------------------------------------------------------------
async def _my_student_id(db: AsyncSession, user) -> uuid.UUID | None:
    res = await db.execute(select(Student.id).where(Student.user_id == user.id))
    return res.scalar_one_or_none()


async def _assert_view(db: AsyncSession, student_id: uuid.UUID, user) -> None:
    """Staff-in-scope or the owning student may view."""
    require_access(user, "roadmaps", Action.view)
    if user.role == UserRole.student:
        if await _my_student_id(db, user) != student_id:
            raise _NOT_FOUND
        return
    await require_student_access(db, student_id, user)


async def _assert_staff(db: AsyncSession, student_id: uuid.UUID, user) -> None:
    """Only staff-in-scope may edit structure."""
    require_access(user, "roadmaps", Action.edit)
    await require_student_access(db, student_id, user)


_ROADMAP_LOADER = (
    selectinload(Roadmap.stages)
    .selectinload(Stage.tasks)
    .selectinload(RoadmapTask.subtasks)
)
_TEMPLATE_LOADER = (
    selectinload(RoadmapTemplate.stages)
    .selectinload(TemplateStage.tasks)
    .selectinload(TemplateTask.subtasks)
)


async def _load_roadmap(db: AsyncSession, roadmap_id: uuid.UUID) -> Roadmap | None:
    res = await db.execute(
        select(Roadmap).where(Roadmap.id == roadmap_id).options(_ROADMAP_LOADER)
    )
    roadmap = res.scalar_one_or_none()
    await attach_flags(db, roadmap)
    await _attach_mentor_name(db, roadmap)
    return roadmap


async def _student_of_roadmap(db: AsyncSession, roadmap_id: uuid.UUID) -> uuid.UUID | None:
    res = await db.execute(select(Roadmap.student_id).where(Roadmap.id == roadmap_id))
    return res.scalar_one_or_none()


# ==========================================================================
# Templates (readable by authenticated users; authored by admin / mzk_manager)
# ==========================================================================
@router.get("/roadmap-templates", response_model=list[TemplateListItem])
async def list_templates(current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    # Students need the read-only list for country UG/Graduate previews.
    res = await db.execute(select(RoadmapTemplate).options(_TEMPLATE_LOADER).order_by(RoadmapTemplate.created_at.desc()))
    items = []
    for t in res.scalars().all():
        task_count = sum(len(s.tasks) for s in t.stages)
        items.append(TemplateListItem(
            id=t.id, name=t.name, country_name=t.country_name, degree=t.degree, locally_edited=t.locally_edited,
            year=t.year, stage_count=len(t.stages), task_count=task_count,
            source_notion_db_id=t.source_notion_db_id,
            source_notion_title=t.source_notion_title,
            source_notion_last_edited_at=t.source_notion_last_edited_at,
        ))
    return items


@router.post("/roadmap-templates", response_model=TemplateOut, status_code=201)
async def create_template(body: TemplateCreate, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    require_access(current_user, "roadmap_templates", Action.manage)
    tpl = RoadmapTemplate(
        name=body.name, country_name=body.country_name, degree=body.degree,
        year=body.year, description=body.description, created_by=current_user.id,
        source_notion_db_id=body.source_notion_db_id,
        source_notion_title=body.source_notion_title,
        source_notion_last_edited_at=body.source_notion_last_edited_at,
    )
    _apply_template_structure(tpl, body.stages)
    db.add(tpl)
    await db.commit()
    return await _get_template_or_404(db, tpl.id)


@router.post("/roadmap-templates/import/notion", status_code=202)
async def start_notion_roadmap_import(body: NotionRoadmapImportRequest, current_user: CurrentUser):
    require_access(current_user, "roadmap_templates", Action.create)
    running = await background_jobs.get_running_job(_IMPORT_JOB_KIND)
    if running:
        raise HTTPException(status_code=409, detail={"message": "Импорт уже запущен", "job_id": str(running.id)})

    job = await background_jobs.create_job(
        _IMPORT_JOB_KIND,
        request=body.model_dump(),
        progress={
            "message": "Импорт Notion запущен",
            "template_index": 0,
            "template_total": 0,
            "task_index": 0,
            "task_total": 0,
        },
    )

    async def runner() -> None:
        from app.core.import_notion_root_roadmaps import run_import_summary

        on_event = background_jobs.make_on_event(job.id)
        try:
            result = await run_import_summary(
                dry_run=body.dry_run,
                only=body.only,
                discover_only=body.discover_only,
                skip_subtasks=body.skip_subtasks,
                on_event=on_event,
            )
            payload = result.as_dict()
            # On a real apply, immediately link questionnaires (анкеты) to the
            # freshly imported tasks so it's one import instead of two separate
            # manual steps. Skipped for discover/dry-run (nothing was written).
            if result.ok and not body.dry_run and not body.discover_only:
                try:
                    on_event({"message": "Импорт анкет: связываю формы Notion с задачами…"})
                    from app.core.link_notion_questionnaires import run as run_link

                    payload["questionnaires"] = await run_link(on_event=on_event)
                    on_event({"message": "Импорт анкет завершён"})
                except Exception as exc:
                    # Questionnaire linking is best-effort — a roadmap import that
                    # succeeded shouldn't be reported as failed if only анкеты broke.
                    payload["questionnaires_error"] = str(exc)
                    on_event({"message": f"Импорт анкет не удался: {exc}"})
            await background_jobs.finish_job(
                job.id, status="done" if result.ok else "failed", result=payload, error=result.error,
            )
        except Exception as exc:
            await background_jobs.finish_job(job.id, status="failed", error=str(exc))

    asyncio.create_task(runner())
    return background_jobs.serialize(job)


@router.get("/roadmap-templates/import/notion/{job_id}")
async def get_notion_roadmap_import_job(job_id: str, current_user: CurrentUser):
    require_access(current_user, "roadmap_templates", Action.create)
    job = await background_jobs.get_job(_IMPORT_JOB_KIND, job_id)
    if not job:
        raise _NOT_FOUND
    return background_jobs.serialize(job)


@router.get("/roadmap-templates/import/notion")
async def list_notion_roadmap_import_jobs(current_user: CurrentUser):
    require_access(current_user, "roadmap_templates", Action.create)
    jobs = await background_jobs.list_jobs(_IMPORT_JOB_KIND, limit=10)
    return [background_jobs.serialize(job) for job in jobs]


@router.get("/roadmap-templates/{template_id}", response_model=TemplateOut)
async def get_template(template_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    # Read-only template detail powers the country preview in both cabinets.
    return await _get_template_or_404(db, template_id)


@router.patch("/roadmap-templates/{template_id}", response_model=TemplateOut)
async def update_template(template_id: uuid.UUID, body: TemplateMetaUpdate, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    require_access(current_user, "roadmap_templates", Action.manage)
    await _lock_template(db, template_id)
    tpl = await _get_template_or_404(db, template_id)
    tpl.locally_edited = True
    tpl.revision += 1
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(tpl, field, value)
    await db.commit()
    return await _get_template_or_404(db, template_id)


@router.delete("/roadmap-templates/{template_id}", status_code=204)
async def delete_template(template_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    require_access(current_user, "roadmap_templates", Action.manage)
    tpl = await db.get(RoadmapTemplate, template_id)
    if not tpl:
        raise _NOT_FOUND
    await db.delete(tpl)
    await db.commit()


@router.put("/roadmap-templates/{template_id}/structure", response_model=TemplateOut)
async def put_structure(template_id: uuid.UUID, body: StructureIn, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    require_access(current_user, "roadmap_templates", Action.manage)
    await _lock_template(db, template_id)
    tpl = await _get_template_or_404(db, template_id)
    tpl.locally_edited = True
    tpl.revision += 1
    for s in list(tpl.stages):
        await db.delete(s)
    await db.flush()
    tpl.stages = []
    _apply_template_structure(tpl, body.stages)
    await db.commit()
    return await _get_template_or_404(db, template_id)


@router.put("/roadmap-templates/{template_id}", response_model=TemplateOut)
async def save_template(template_id: uuid.UUID, body: TemplateSave, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    require_access(current_user, "roadmap_templates", Action.manage)
    await _lock_template(db, template_id)
    tpl = await _get_template_or_404(db, template_id)
    if tpl.revision != body.revision:
        raise HTTPException(status_code=409, detail="Шаблон уже изменён. Откройте его заново перед сохранением.")
    for field, value in body.model_dump(exclude={"stages", "revision"}).items():
        setattr(tpl, field, value)
    for stage in list(tpl.stages):
        await db.delete(stage)
    await db.flush()
    tpl.stages = []
    _apply_template_structure(tpl, body.stages)
    tpl.locally_edited = True
    tpl.revision += 1
    await db.commit()
    return await _get_template_or_404(db, template_id)


@router.post("/roadmap-templates/{template_id}/assign", response_model=RoadmapOut, status_code=201)
async def assign_template(template_id: uuid.UUID, body: AssignRequest, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    await _assert_staff(db, body.student_id, current_user)
    tpl = await _get_template_or_404(db, template_id)

    # A student can have several roadmaps active at once (e.g. parallel
    # applications to different countries/programs) — no longer blocked here.
    mentor_id = body.mentor_id
    if mentor_id is None and current_user.role == UserRole.mentor:
        mentor_id = current_user.id
    if mentor_id is None:
        mentor_id = await primary_mentor_id(db, body.student_id)
    if mentor_id is not None:
        await ensure_assignment_exists(db, body.student_id, mentor_id)

    roadmap = Roadmap(
        student_id=body.student_id, mentor_id=mentor_id, template_id=tpl.id,
        name=body.name or tpl.name, country_name=tpl.country_name,
        degree=tpl.degree, year=body.year or tpl.year,
    )
    db.add(roadmap)
    await db.flush()  # assign roadmap.id before creating children

    # Срок = день назначения + число дней из шаблона. День берём по Алматы:
    # сервер живёт в UTC, и назначение до 05:00 считалось бы от вчера.
    today = datetime.now(ZoneInfo(settings.COMPANY_TIMEZONE)).date()
    created_tasks: list[RoadmapTask] = []
    for ts in tpl.stages:
        stage = Stage(roadmap_id=roadmap.id, name=ts.name, description=ts.description, position=ts.position)
        db.add(stage)
        await db.flush()  # assign stage.id
        for tt in ts.tasks:
            due = _deadline_from_offset(today, tt.due_offset_days)
            task = RoadmapTask(
                student_id=body.student_id, stage_id=stage.id, roadmap_id=roadmap.id,
                source_notion_page_id=tt.source_notion_page_id,
                title=tt.title, description=tt.description,
                expected_result=tt.expected_result,
                needs_document=tt.needs_document,
                needs_zoom=tt.needs_zoom,
                questionnaire_url=tt.questionnaire_url,
                priority=tt.priority,
                audience=tt.audience, due_date=due, position=tt.position, created_by=current_user.id,
            )
            task.subtasks = [
                RoadmapSubtask(
                    title=st.title,
                    source_notion_page_id=st.source_notion_page_id,
                    position=st.position,
                    due_date=_deadline_from_offset(today, st.due_offset_days),
                )
                for st in tt.subtasks
            ]
            db.add(task)
            created_tasks.append(task)

    # Auto-attach native questionnaires (from Notion-imported templates) to tasks
    # that carry a form link, so anketas appear under the roadmap automatically.
    await db.flush()
    for task in created_tasks:
        await seed_questionnaire_for_task(db, task, current_user.id)

    await db.commit()
    return await _load_roadmap(db, roadmap.id)


# ==========================================================================
# Live roadmap — read
# ==========================================================================
@router.get("/students/{student_id}/roadmap", response_model=list[RoadmapOut])
async def get_student_roadmap(student_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    """A student can have several roadmaps active at once — returns all of
    them, newest first."""
    await _assert_view(db, student_id, current_user)
    roadmaps = await _active_roadmaps(db, student_id)
    # _assert_view пускает и владеющего студента, поэтому скрытое режется по
    # роли вызывающего, а не по маршруту: иначе студент увидел бы придержанные
    # этапы, зайдя сюда вместо /portal/roadmap.
    if current_user.role == UserRole.student:
        return _strip_hidden_for_student(roadmaps)
    return roadmaps


@router.get("/roadmaps/{roadmap_id}", response_model=RoadmapOut)
async def get_roadmap(roadmap_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    """Fetch one specific roadmap by id — used to refresh a single roadmap
    after an edit, now that a student can have several active at once."""
    student_id = await _student_of_roadmap(db, roadmap_id)
    if student_id is None:
        raise _NOT_FOUND
    await _assert_view(db, student_id, current_user)
    roadmap = await _load_roadmap(db, roadmap_id)
    if roadmap is None:
        raise _NOT_FOUND
    if current_user.role == UserRole.student:
        return _strip_hidden_for_student([roadmap])[0]
    return roadmap


@router.get("/portal/roadmap", response_model=list[RoadmapOut])
async def get_my_roadmap(current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    require_access(current_user, "portal", Action.view)
    sid = await _my_student_id(db, current_user)
    if not sid:
        raise HTTPException(status_code=404, detail="К аккаунту не привязана карточка студента")
    return _strip_hidden_for_student(await _active_roadmaps(db, sid))


@router.get("/students/{student_id}/tasks", response_model=list[TaskFlatOut])
async def get_student_tasks(student_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    await _assert_view(db, student_id, current_user)
    return await learner_service.student_tasks(db, student_id, for_student=current_user.role == UserRole.student)


@router.get("/portal/tasks", response_model=list[TaskFlatOut])
async def get_my_tasks(current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    require_access(current_user, "portal", Action.view)
    sid = await _my_student_id(db, current_user)
    if not sid:
        raise HTTPException(status_code=404, detail="К аккаунту не привязана карточка студента")
    return await learner_service.student_tasks(db, sid, for_student=True)


# ==========================================================================
# Заявки студента о выполнении + ревью ментора (см. STUDENT_MENTOR_FLOW_PLAN.md)
# status остаётся истиной ментора; заявка живёт в review_status.
# ==========================================================================
_ALREADY_DONE = HTTPException(status_code=409, detail="Задача уже подтверждена ментором", headers={"X-Error-Code": "ALREADY_DONE"})
_NOT_PENDING = HTTPException(status_code=409, detail="Заявка не найдена или уже разобрана", headers={"X-Error-Code": "NOT_PENDING"})
_ALREADY_REVIEWED = HTTPException(status_code=409, detail="Задача уже разобрана", headers={"X-Error-Code": "ALREADY_REVIEWED"})
_ROADMAP_ARCHIVED = HTTPException(status_code=409, detail="Roadmap в архиве", headers={"X-Error-Code": "ROADMAP_ARCHIVED"})


async def _student_claim_context(
    db: AsyncSession, task_id: uuid.UUID, current_user
) -> tuple[uuid.UUID, RoadmapTask, uuid.UUID | None]:
    """Общий guard T1/T2: свой активный roadmap, applicant-задача, строка залочена.

    Чужая задача отвечает 404, а не 403 — существование чужих задач не раскрывается
    (та же семантика, что у _assert_view).
    """
    require_access(current_user, "portal", Action.view)
    sid = await _my_student_id(db, current_user)
    if not sid:
        raise HTTPException(status_code=404, detail="К аккаунту не привязана карточка студента")
    res = await db.execute(
        select(RoadmapTask).where(RoadmapTask.id == task_id).with_for_update()
    )
    task = res.scalar_one_or_none()
    if not task or task.deleted_at is not None:
        raise _NOT_FOUND
    if not task.roadmap_id:
        _, _, participation = await learner_service.task_context(db, task, current_user, actionable=True)
        return sid, task, participation.mentor_id if participation else None
    rm = await db.execute(
        select(Roadmap.student_id, Roadmap.status, Roadmap.mentor_id).where(Roadmap.id == task.roadmap_id)
    )
    row = rm.one_or_none()
    if not row or row.student_id != sid:
        raise _NOT_FOUND
    if row.status != RoadmapStatus.active:
        raise _ROADMAP_ARCHIVED
    if task.audience != TaskAudience.applicant:
        raise _FORBIDDEN
    # Придержанной задачи для студента не существует: 404, а не 403 — иначе по
    # коду ответа можно нащупать, что задача есть, просто скрыта.
    stage_visible = (
        await db.execute(select(Stage.visible_to_student).where(Stage.id == task.stage_id))
    ).scalar_one_or_none()
    if not task_visible_to_student(
        audience=task.audience,
        task_visible=task.visible_to_student,
        stage_visible=bool(stage_visible),
    ):
        raise _NOT_FOUND
    return sid, task, row.mentor_id


async def _claim_payload(db: AsyncSession, roadmap_id: uuid.UUID, task_id: uuid.UUID) -> TaskClaimOut:
    """Обогащённый ответ заявки: задача + прогресс roadmap — портал реагирует без рефетча."""
    if roadmap_id is None:
        task = (await db.execute(learner_service.task_query().where(RoadmapTask.id == task_id))).scalar_one()
        return TaskClaimOut(task=await learner_service.flat_task(db, task), progress=ClaimProgressOut(done=int(task.status == RoadmapItemStatus.done), pending=int(task.review_status == TaskReviewStatus.pending), total=1), stage_claimed=False)
    roadmap = await _load_roadmap(db, roadmap_id)
    done = pending = total = 0
    the_stage = the_task = None
    for stage in roadmap.stages:
        for t in stage.tasks:
            total += 1
            if t.status == RoadmapItemStatus.done:
                done += 1
            elif t.review_status == TaskReviewStatus.pending:
                pending += 1
            if t.id == task_id:
                the_stage, the_task = stage, t
    if the_task is None:
        raise _NOT_FOUND
    stage_claimed = all(
        t.status == RoadmapItemStatus.done or t.review_status == TaskReviewStatus.pending
        for t in the_stage.tasks
    )
    return TaskClaimOut(
        task=_flat_task_out(the_stage, the_task),
        progress=ClaimProgressOut(done=done, pending=pending, total=total),
        stage_claimed=stage_claimed,
    )


_TASK_KEY = "[task:{}]"  # идентичность задачи в body нотификации — для дедупа и снятия


@router.post("/portal/tasks/{task_id}/complete", response_model=TaskClaimOut)
async def claim_task_complete(task_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    """T1: студент отмечает задачу выполненной — заявка на ревью ментора."""
    sid, task, mentor_id = await _student_claim_context(db, task_id, current_user)
    if not task.roadmap_id or not task.requires_review or task.requires_evidence:
        await learner_service.complete(db, task, current_user)
        return await _claim_payload(db, task.roadmap_id, task.id)
    if task.activity_participation_id:
        await learner_service.task_context(db, task, current_user, actionable=True)
    if task.status == RoadmapItemStatus.done:
        raise _ALREADY_DONE
    if task.review_status == TaskReviewStatus.pending:
        return await _claim_payload(db, task.roadmap_id, task.id)  # идемпотентный повтор
    old_review = task.review_status.value
    task.review_status = TaskReviewStatus.pending
    task.completed_by = current_user.id
    task.completed_at = datetime.now(timezone.utc)
    await log_change(
        db, "roadmap_task", task.id, "review_status", old_review, "pending",
        str(current_user.id), source="portal",
    )
    if mentor_id is None:
        mentor_id = await primary_mentor_id(db, sid)
    task_key = _TASK_KEY.format(task.id)
    fresh_notes = []
    if mentor_id:
        if not await has_unread(db, mentor_id, kind="task_review_requested", body_contains=task_key):
            fresh_notes.append(notify(
                db, mentor_id, kind="task_review_requested",
                title="Студент отметил задачу выполненной",
                body=f"{task.title} {task_key}",
                link="/workspace/review", priority="high",
            ))
    else:
        # Без ментора — одна агрегированная строка в день на менеджера, не веерный шторм.
        day_key = f"[unassigned:{date.today().isoformat()}]"
        managers = await db.execute(
            select(User.id).where(
                User.role.in_((UserRole.admin, UserRole.mzk_manager, UserRole.academic_head)),
                User.is_active == True,  # noqa: E712
            )
        )
        for uid in managers.scalars().all():
            if not await has_unread(db, uid, kind="task_review_requested", body_contains=day_key):
                fresh_notes.append(notify(
                    db, uid, kind="task_review_requested",
                    title="Заявки студентов без ментора",
                    body=f"Студенты без ментора отмечают задачи — загляните в очередь {day_key}",
                    link="/workspace/review", priority="high",
                ))
    await db.commit()
    for note in fresh_notes:
        await db.refresh(note)
        await push_notification(note)
    if mentor_id:
        await push_ws([mentor_id], "task.review_requested", {
            "task_id": str(task.id), "student_id": str(sid), "roadmap_id": str(task.roadmap_id),
            "title": task.title, "completed_at": task.completed_at.isoformat(),
        })
    await push_ws(
        [current_user.id] + ([mentor_id] if mentor_id else []),
        "roadmap.updated", {"student_id": str(sid), "roadmap_id": str(task.roadmap_id)},
    )
    return await _claim_payload(db, task.roadmap_id, task.id)


@router.delete("/portal/tasks/{task_id}/complete", response_model=TaskClaimOut)
async def unclaim_task_complete(task_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    """T2: студент снимает свою заявку, пока ментор её не разобрал."""
    sid, task, mentor_id = await _student_claim_context(db, task_id, current_user)
    if task.review_status != TaskReviewStatus.pending:
        raise _NOT_PENDING
    task.review_status = TaskReviewStatus.none
    task.completed_by = None
    task.completed_at = None
    await log_change(
        db, "roadmap_task", task.id, "review_status", "pending", "none",
        str(current_user.id), source="portal",
    )
    if mentor_id is None:
        mentor_id = await primary_mentor_id(db, sid)
    if mentor_id:
        # Снимаем непрочитанный колокольчик именно этой задачи (ключ — task_id в body).
        await dismiss_unread(db, mentor_id, kind="task_review_requested", body_contains=_TASK_KEY.format(task.id))
    await db.commit()
    await push_ws(
        [current_user.id] + ([mentor_id] if mentor_id else []),
        "roadmap.updated", {"student_id": str(sid), "roadmap_id": str(task.roadmap_id)},
    )
    return await _claim_payload(db, task.roadmap_id, task.id)


@router.post("/roadmap-tasks/{task_id}/review", response_model=RoadmapOut | TaskFlatOut)
async def review_task(task_id: uuid.UUID, body: TaskReviewIn, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    """T3/T4: ментор подтверждает заявку или возвращает с комментарием."""
    if body.action not in ("approve", "return"):
        raise HTTPException(status_code=422, detail="action: approve | return")
    res = await db.execute(
        select(RoadmapTask).where(RoadmapTask.id == task_id).with_for_update()
    )
    task = res.scalar_one_or_none()
    if not task or task.deleted_at is not None:
        raise _NOT_FOUND
    if not task.roadmap_id:
        await learner_service.review(db, task, current_user, body.action, body.comment)
        return await learner_service.flat_task(db, task)
    student_id = await _student_of_roadmap(db, task.roadmap_id)
    await _assert_staff(db, student_id, current_user)
    if task.activity_participation_id:
        await learner_service.task_context(db, task, current_user, edit=True, actionable=True)
    if task.review_status != TaskReviewStatus.pending:
        raise _ALREADY_REVIEWED
    comment = (body.comment or "").strip()
    if body.action == "return" and not comment:
        raise HTTPException(
            status_code=422, detail="Комментарий обязателен при возврате",
            headers={"X-Error-Code": "COMMENT_REQUIRED"},
        )
    old_status = task.status.value
    task.reviewed_by = current_user.id
    task.reviewed_at = datetime.now(timezone.utc)
    if body.action == "approve":
        task.status = RoadmapItemStatus.done
        task.review_status = TaskReviewStatus.approved
        if comment:
            task.review_comment = comment
        note_kind, note_title, note_priority = "task_approved", "Ментор подтвердил задачу", "normal"
    else:
        task.status = RoadmapItemStatus.in_progress
        task.review_status = TaskReviewStatus.returned
        task.review_comment = comment
        note_kind, note_title, note_priority = "task_returned", "Задача возвращена с комментарием", "high"
    await log_change(
        db, "roadmap_task", task.id, "status", old_status, task.status.value,
        str(current_user.id), source="workspace_review",
    )
    await log_change(
        db, "roadmap_task", task.id, "review_status", "pending", task.review_status.value,
        str(current_user.id), source="workspace_review",
    )
    if comment:
        await log_change(
            db, "roadmap_task", task.id, "review_comment", None, comment,
            str(current_user.id), source="workspace_review",
        )
    student_user_id = (
        await db.execute(select(Student.user_id).where(Student.id == student_id))
    ).scalar_one_or_none()
    note = None
    if student_user_id:
        note_body = task.title if body.action == "approve" else f"{task.title} — {comment}"
        note = notify(
            db, student_user_id, kind=note_kind, title=note_title,
            body=note_body, link="/portal/tasks", priority=note_priority,
        )
    await db.commit()
    if note:
        await db.refresh(note)
        await push_notification(note)
    if student_user_id:
        await push_ws([student_user_id], "task.review_done", {
            "task_id": str(task.id), "action": body.action, "status": task.status.value,
            "review_status": task.review_status.value, "comment": comment or None, "title": task.title,
        })
    await push_ws(
        [u for u in (student_user_id, current_user.id) if u],
        "roadmap.updated", {"student_id": str(student_id), "roadmap_id": str(task.roadmap_id)},
    )
    return await _load_roadmap(db, task.roadmap_id)


@router.patch("/roadmaps/{roadmap_id}/archive", response_model=RoadmapOut)
async def archive_roadmap(roadmap_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    """Retires one of a student's roadmaps without deleting it — used when a
    student has several active roadmaps and one of them is no longer needed
    (e.g. an application track was dropped)."""
    student_id = await _student_of_roadmap(db, roadmap_id)
    if student_id is None:
        raise _NOT_FOUND
    await _assert_staff(db, student_id, current_user)
    roadmap = await db.get(Roadmap, roadmap_id)
    roadmap.status = RoadmapStatus.archived
    await db.commit()
    return await _load_roadmap(db, roadmap_id)


# ==========================================================================
# Live roadmap — mutations
# ==========================================================================
@router.patch("/stages/{stage_id}", response_model=RoadmapOut)
async def update_stage(stage_id: uuid.UUID, body: StageUpdate, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    stage = await db.get(Stage, stage_id)
    if not stage:
        raise _NOT_FOUND
    student_id = await _student_of_roadmap(db, stage.roadmap_id)
    # Roadmap is mentor-managed end to end — students only fill questionnaires
    # and view progress, they never edit stage/task status directly anymore.
    await _assert_staff(db, student_id, current_user)
    data = body.model_dump(exclude_unset=True)
    # Stage status is chosen by staff independently of team and task progress.
    for field, value in data.items():
        setattr(stage, field, value)
    await db.commit()
    return await _load_roadmap(db, stage.roadmap_id)


class OrderIn(BaseModel):
    ids: list[uuid.UUID]


@router.put("/stages/{stage_id}/task-order", response_model=RoadmapOut)
async def reorder_tasks(stage_id: uuid.UUID, body: OrderIn, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    """Порядок задач внутри этапа. Задача из другого этапа того же roadmap,
    попавшая в список, переносится в этот этап."""
    stage = await db.get(Stage, stage_id)
    if not stage:
        raise _NOT_FOUND
    student_id = await _student_of_roadmap(db, stage.roadmap_id)
    await _assert_staff(db, student_id, current_user)
    if len(set(body.ids)) != len(body.ids):
        raise HTTPException(422, "Задача указана дважды")
    tasks = {t.id: t for t in (await db.execute(select(RoadmapTask).where(
        RoadmapTask.id.in_(body.ids), RoadmapTask.roadmap_id == stage.roadmap_id, RoadmapTask.deleted_at.is_(None),
    ))).scalars()}
    if len(tasks) != len(body.ids):
        raise HTTPException(422, "Задача не из этого roadmap")
    here = set((await db.execute(select(RoadmapTask.id).where(
        RoadmapTask.stage_id == stage.id, RoadmapTask.deleted_at.is_(None)))).scalars())
    if not here <= set(body.ids):
        raise HTTPException(422, "Передайте все задачи этапа")
    for index, task_id in enumerate(body.ids):
        task = tasks[task_id]
        if task.stage_id != stage.id:
            await log_change(db, "roadmap_task", task.id, "stage_id", str(task.stage_id), str(stage.id), str(current_user.id), source="workspace")
            task.stage_id = stage.id
        task.position = index
    roadmap_id = stage.roadmap_id
    await db.commit()
    # Иначе selectinload вернёт закешированные коллекции этапов со старым порядком.
    db.expire_all()
    return await _load_roadmap(db, roadmap_id)


@router.post("/roadmap-tasks", response_model=RoadmapOut, status_code=201)
async def create_task(body: TaskCreate, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    stage = await db.get(Stage, body.stage_id)
    if not stage:
        raise _NOT_FOUND
    student_id = await _student_of_roadmap(db, stage.roadmap_id)
    await _assert_staff(db, student_id, current_user)
    if body.activity_participation_id:
        require_access(current_user, "portfolio", Action.manage)
        await validate_activity_task(db, body.activity_participation_id, student_id)
    last_position = (
        await db.execute(select(RoadmapTask.position).where(RoadmapTask.stage_id == stage.id).order_by(RoadmapTask.position.desc()).limit(1))
    ).scalar_one_or_none()
    task = RoadmapTask(
        activity_participation_id=body.activity_participation_id,
        student_id=student_id, stage_id=stage.id, roadmap_id=stage.roadmap_id, title=body.title,
        description=body.description,
        expected_result=body.expected_result,
        needs_document=body.needs_document,
        needs_zoom=body.needs_zoom,
        questionnaire_url=body.questionnaire_url,
        priority=body.priority, audience=body.audience,
        due_date=body.due_date, created_by=current_user.id, position=(last_position or 0) + 1,
    )
    db.add(task)
    await db.commit()
    return await _load_roadmap(db, stage.roadmap_id)


@router.patch("/roadmap-tasks/{task_id}", response_model=RoadmapOut | TaskFlatOut)
async def update_task(task_id: uuid.UUID, body: TaskUpdate, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    # Staff-only: студент заявляет выполнение через /portal/tasks/{id}/complete,
    # это отдельный контракт без единого записываемого поля.
    task = await db.get(RoadmapTask, task_id)
    if not task or task.deleted_at is not None:
        raise _NOT_FOUND
    if not task.roadmap_id:
        await learner_service.task_context(db, task, current_user, edit=True, actionable=True)
        data = body.model_dump(exclude_unset=True)
        # Шаг Portfolio UP с проверкой закрывается только решением по отправке ученика.
        if (task.activity_participation_id and task.requires_review and data.get('status') == RoadmapItemStatus.done
                and task.review_status != TaskReviewStatus.pending):
            raise HTTPException(409, 'Шаг закрывается через проверку')
        if task.review_status == TaskReviewStatus.pending and data.get('status') == RoadmapItemStatus.done:
            await learner_service.review(db, task, current_user, 'approve', None)
        else:
            for field, value in data.items():
                if value is None and field not in ('due_date', 'questionnaire_url'): raise HTTPException(422, 'Поле не может быть пустым')
                old = getattr(task, field)
                setattr(task, field, value)
                await log_change(db, 'roadmap_task', task.id, field, old, value, str(current_user.id), source='workspace')
            if 'status' in data:
                task.review_status = TaskReviewStatus.none
            await db.commit()
        loaded = (await db.execute(learner_service.task_query().where(RoadmapTask.id == task.id))).scalar_one()
        return await learner_service.flat_task(db, loaded)
    student_id = await _student_of_roadmap(db, task.roadmap_id)
    await _assert_staff(db, student_id, current_user)
    data = body.model_dump(exclude_unset=True)
    was_pending = task.review_status == TaskReviewStatus.pending
    old_values = {field: getattr(task, field) for field in data}
    for field, value in data.items():
        setattr(task, field, value)
    edited = {field for field in data if field in {"title", "description", "expected_result", "priority", "due_date", "needs_document", "needs_zoom", "questionnaire_url"}}
    if edited:
        task.manual_fields = sorted(set(task.manual_fields or []) | edited)
    def _plain(v):
        return v.value if hasattr(v, "value") else (v.isoformat() if hasattr(v, "isoformat") else v)
    for field, value in data.items():
        if _plain(old_values[field]) != _plain(value):
            await log_change(
                db, "roadmap_task", task.id, field, _plain(old_values[field]), _plain(value),
                str(current_user.id), source="workspace",
            )
    # T5: staff-правка поверх pending-заявки = неявное ревью; студент узнаёт о судьбе заявки.
    implicit_note = None
    student_user_id = None
    if (
        not was_pending
        and "status" in data
        and task.review_status == TaskReviewStatus.approved
        and task.status != RoadmapItemStatus.done
    ):
        # Разжалование подтверждённой задачи (done → planned/in_progress):
        # ось ревью очищается, иначе на не-done задаче остаётся протухший
        # approved со штампами, видимый в портале.
        task.review_status = TaskReviewStatus.none
        task.completed_by = None
        task.completed_at = None
        task.reviewed_by = None
        task.reviewed_at = None
        task.review_comment = None
        await log_change(
            db, "roadmap_task", task.id, "review_status", "approved", "none",
            str(current_user.id), source="workspace",
        )
    # Task edits do not change the stage status chosen by staff.
    if was_pending and "status" in data:
        task.reviewed_by = current_user.id
        task.reviewed_at = datetime.now(timezone.utc)
        if task.status == RoadmapItemStatus.done:
            task.review_status = TaskReviewStatus.approved
            verdict, note_kind, note_title = "approved", "task_approved", "Ментор подтвердил задачу"
        else:
            task.review_status = TaskReviewStatus.none
            task.completed_by = None
            task.completed_at = None
            verdict, note_kind, note_title = "none", "task_returned", "Ментор обновил задачу — заявка снята"
        await log_change(
            db, "roadmap_task", task.id, "review_status", "pending", verdict,
            str(current_user.id), source="workspace",
        )
        student_user_id = (
            await db.execute(select(Student.user_id).where(Student.id == student_id))
        ).scalar_one_or_none()
        if student_user_id:
            implicit_note = notify(
                db, student_user_id, kind=note_kind, title=note_title,
                body=task.title, link="/portal/tasks",
                priority="normal" if verdict == "approved" else "high",
            )
    await db.commit()
    if implicit_note:
        await db.refresh(implicit_note)
        await push_notification(implicit_note)
    if student_user_id:
        await push_ws([student_user_id], "task.review_done", {
            "task_id": str(task.id), "action": "approve" if task.review_status == TaskReviewStatus.approved else "dismiss",
            "status": task.status.value, "review_status": task.review_status.value,
            "comment": None, "title": task.title,
        })
    return await _load_roadmap(db, task.roadmap_id)


@router.delete("/roadmap-tasks/{task_id}", status_code=204)
async def delete_task(task_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    task = await db.get(RoadmapTask, task_id)
    if not task or task.deleted_at is not None:
        raise _NOT_FOUND
    await learner_service.task_context(db, task, current_user, edit=True, actionable=True)
    task.deleted_at = datetime.now(timezone.utc)
    await db.commit()


@router.post("/roadmap-tasks/{task_id}/restore", response_model=RoadmapOut)
async def restore_task(task_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    task = await db.get(RoadmapTask, task_id)
    if not task or not task.deleted_at:
        raise _NOT_FOUND
    await _assert_staff(db, await _student_of_roadmap(db, task.roadmap_id), current_user)
    task.deleted_at = None
    await db.commit()
    return await _load_roadmap(db, task.roadmap_id)


@router.post("/roadmap-tasks/{task_id}/subtasks", response_model=RoadmapOut | TaskFlatOut, status_code=201)
async def create_subtask(task_id: uuid.UUID, body: SubtaskCreate, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    task = await db.get(RoadmapTask, task_id)
    if not task or task.deleted_at is not None:
        raise _NOT_FOUND
    await learner_service.task_context(db, task, current_user, edit=True, actionable=True)
    last_position = (
        await db.execute(select(RoadmapSubtask.position).where(RoadmapSubtask.task_id == task.id).order_by(RoadmapSubtask.position.desc()).limit(1))
    ).scalar_one_or_none()
    db.add(RoadmapSubtask(task_id=task.id, title=body.title, due_date=body.due_date, position=(last_position or 0) + 1))
    await db.commit()
    if not task.roadmap_id:
        loaded = (await db.execute(learner_service.task_query().where(RoadmapTask.id == task.id))).scalar_one()
        return await learner_service.flat_task(db, loaded)
    return await _load_roadmap(db, task.roadmap_id)


@router.patch("/roadmap-subtasks/{subtask_id}", response_model=RoadmapOut | TaskFlatOut)
async def update_subtask(subtask_id: uuid.UUID, body: SubtaskUpdate, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    sub = await db.get(RoadmapSubtask, subtask_id)
    if not sub or getattr(sub, "deleted_at", None) is not None:
        raise _NOT_FOUND
    task = await db.get(RoadmapTask, sub.task_id)
    if not task or getattr(task, "deleted_at", None) is not None:
        raise _NOT_FOUND
    if not task.roadmap_id:
        await learner_service.task_context(db, task, current_user, edit=current_user.role != UserRole.student, actionable=True)
        data = body.model_dump(exclude_unset=True)
        if current_user.role == UserRole.student and set(data) - {'is_done'}: raise _FORBIDDEN
        if task.status == RoadmapItemStatus.done or task.review_status == TaskReviewStatus.pending: raise HTTPException(409, 'Шаг уже выполнен или отправлен')
        for field, value in data.items(): setattr(sub, field, value)
        await db.commit()
        loaded = (await db.execute(learner_service.task_query().where(RoadmapTask.id == task.id))).scalar_one()
        return await learner_service.flat_task(db, loaded)
    student_id = await _student_of_roadmap(db, task.roadmap_id)
    data = body.model_dump(exclude_unset=True)
    if current_user.role == UserRole.student:
        # S1: сабтаски — свободный микропрогресс студента (без ревью, с аудитом).
        sid = await _my_student_id(db, current_user)
        if sid != student_id:
            raise _NOT_FOUND  # существование чужих сабтасков не раскрывается
        rm_status = (
            await db.execute(select(Roadmap.status).where(Roadmap.id == task.roadmap_id))
        ).scalar_one_or_none()
        if rm_status != RoadmapStatus.active:
            raise _ROADMAP_ARCHIVED
        if task.audience != TaskAudience.applicant:
            raise _FORBIDDEN
        if set(data) - {"is_done"}:
            raise HTTPException(
                status_code=403, detail="Студенту доступна только отметка выполнения",
                headers={"X-Error-Code": "FIELD_FORBIDDEN"},
            )
        source = "portal"
    else:
        await _assert_staff(db, student_id, current_user)
        source = "workspace"
    old_is_done = sub.is_done
    old_due_date = sub.due_date
    old_title = sub.title
    old_position = getattr(sub, "position", 0)
    for field, value in data.items():
        setattr(sub, field, value)
    edited = {field for field in data if field in {"title", "due_date", "position"}}
    if edited:
        sub.manual_fields = sorted(set(getattr(sub, "manual_fields", None) or []) | edited)
    if "is_done" in data and old_is_done != sub.is_done:
        await log_change(
            db, "roadmap_subtask", sub.id, "is_done", str(old_is_done), str(sub.is_done),
            str(current_user.id), source=source,
        )
    if "due_date" in data and old_due_date != sub.due_date:
        await log_change(
            db, "roadmap_subtask", sub.id, "due_date",
            old_due_date.isoformat() if old_due_date else "", sub.due_date.isoformat() if sub.due_date else "",
            str(current_user.id), source=source,
        )
    if "title" in data and old_title != sub.title:
        await log_change(db, "roadmap_subtask", sub.id, "title", old_title, sub.title, str(current_user.id), source=source)
    if "position" in data and old_position != sub.position:
        await log_change(db, "roadmap_subtask", sub.id, "position", old_position, sub.position, str(current_user.id), source=source)
    await db.commit()
    return await _load_roadmap(db, task.roadmap_id)


@router.delete("/roadmap-subtasks/{subtask_id}", status_code=204)
async def delete_subtask(subtask_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    sub = await db.get(RoadmapSubtask, subtask_id)
    if not sub or sub.deleted_at is not None:
        raise _NOT_FOUND
    task = await db.get(RoadmapTask, sub.task_id)
    student_id = await _student_of_roadmap(db, task.roadmap_id)
    await _assert_staff(db, student_id, current_user)
    sub.deleted_at = datetime.now(timezone.utc)
    await db.commit()


@router.post("/roadmap-subtasks/{subtask_id}/restore", response_model=RoadmapOut)
async def restore_subtask(subtask_id: uuid.UUID, current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]):
    sub = await db.get(RoadmapSubtask, subtask_id)
    if not sub or not sub.deleted_at:
        raise _NOT_FOUND
    task = await db.get(RoadmapTask, sub.task_id)
    await _assert_staff(db, await _student_of_roadmap(db, task.roadmap_id), current_user)
    sub.deleted_at = None
    await db.commit()
    return await _load_roadmap(db, task.roadmap_id)


# --------------------------------------------------------------------------
# internal helpers
# --------------------------------------------------------------------------
def _apply_template_structure(tpl: RoadmapTemplate, stages: list) -> None:
    for si, s in enumerate(stages):
        stage = TemplateStage(name=s.name, description=s.description, position=si)
        for ti, t in enumerate(s.tasks):
            task = TemplateTask(
                title=t.title, description=t.description,
                expected_result=t.expected_result,
                needs_document=t.needs_document,
                needs_zoom=t.needs_zoom,
                questionnaire_url=t.questionnaire_url,
                source_notion_page_id=t.source_notion_page_id,
                priority=t.priority,
                audience=t.audience, due_offset_days=t.due_offset_days, position=ti,
            )
            task.subtasks = [
                TemplateSubtask(
                    title=st.title,
                    due_offset_days=st.due_offset_days,
                    position=sti,
                    source_notion_page_id=st.source_notion_page_id,
                )
                for sti, st in enumerate(t.subtasks)
            ]
            stage.tasks.append(task)
        tpl.stages.append(stage)


async def _lock_template(db: AsyncSession, template_id: uuid.UUID) -> None:
    result = await db.execute(select(RoadmapTemplate.id).where(RoadmapTemplate.id == template_id).with_for_update())
    if result.scalar_one_or_none() is None:
        raise _NOT_FOUND


async def _get_template_or_404(db: AsyncSession, template_id: uuid.UUID) -> RoadmapTemplate:
    res = await db.execute(
        select(RoadmapTemplate).where(RoadmapTemplate.id == template_id).options(_TEMPLATE_LOADER)
    )
    tpl = res.scalar_one_or_none()
    if not tpl:
        raise _NOT_FOUND
    return tpl


def _flat_task_out(stage: Stage, task: RoadmapTask) -> TaskFlatOut:
    return TaskFlatOut(
        id=task.id, student_id=task.student_id, requires_review=task.requires_review, requires_evidence=task.requires_evidence, result_text=task.result_text, stage_id=task.stage_id, roadmap_id=task.roadmap_id,
        activity_participation_id=task.activity_participation_id,
        stage_name=stage.name, stage_position=stage.position,
        title=task.title, description=task.description,
        expected_result=task.expected_result,
        needs_document=task.needs_document,
        needs_zoom=task.needs_zoom,
        questionnaire_url=task.questionnaire_url,
        priority=task.priority, audience=task.audience, status=task.status,
        review_status=task.review_status,
        completed_at=task.completed_at, reviewed_at=task.reviewed_at,
        review_comment=task.review_comment,
        due_date=task.due_date, position=task.position,
        subtasks=[RoadmapSubtaskOut.model_validate(st) for st in task.subtasks if st.deleted_at is None],
    )


def _flatten_tasks(roadmaps: list[Roadmap], *, for_student: bool = False) -> list[TaskFlatOut]:
    """Плоский список задач.

    `for_student=True` убирает скрытое (см. roadmap_rules.task_visible_to_student).
    Флаг обязателен именно здесь: этот же хелпер обслуживает staff-роут
    /students/{id}/tasks, которому скрытые задачи видеть как раз нужно.
    """
    return [
        _flat_task_out(stage, task)
        for roadmap in roadmaps
        for stage in roadmap.stages
        for task in stage.tasks
        if task.deleted_at is None
        if not for_student
        or task_visible_to_student(
            audience=task.audience,
            task_visible=task.visible_to_student,
            stage_visible=stage.visible_to_student,
        )
    ]


def _strip_hidden_for_student(roadmaps: list[Roadmap]) -> list[Roadmap]:
    """Выбрасывает скрытые этапы и задачи из уже загруженных роадмапов.

    Мутирует коллекции в загруженных объектах, а не БД: сессия дальше только
    сериализуется в ответ. Скрытый этап уходит целиком, чтобы студент не видел
    даже его название и прогресс.
    """
    from sqlalchemy.orm.attributes import set_committed_value
    for roadmap in roadmaps:
        roadmap.stages = [s for s in roadmap.stages if s.visible_to_student]
        for stage in roadmap.stages:
            # Материалы этапа — рабочие записи команды, ученику их не показываем.
            # set_committed_value: не помечать объект изменённым (никакого UPDATE).
            set_committed_value(stage, "materials_text", None)
            stage.tasks = [
                t
                for t in stage.tasks
                if t.deleted_at is None and task_visible_to_student(
                    audience=t.audience,
                    task_visible=t.visible_to_student,
                    stage_visible=stage.visible_to_student,
                )
            ]
    return roadmaps


async def _active_roadmaps(db: AsyncSession, student_id: uuid.UUID) -> list[Roadmap]:
    """A student may have several roadmaps active at once (parallel
    applications to different countries/programs) — this returns all of
    them, newest first."""
    res = await db.execute(
        select(Roadmap)
        .where(Roadmap.student_id == student_id, Roadmap.status == RoadmapStatus.active)
        .order_by(Roadmap.created_at.desc())
        .options(_ROADMAP_LOADER)
    )
    roadmaps = list(res.scalars().all())
    for roadmap in roadmaps:
        await attach_flags(db, roadmap)
        await _attach_mentor_name(db, roadmap)
    return roadmaps


async def _attach_mentor_name(db: AsyncSession, roadmap: Roadmap | None) -> None:
    """Stamp a transient `mentor_name` attribute for RoadmapOut serialisation."""
    if roadmap is None:
        return
    roadmap.mentor_name = None
    if roadmap.mentor_id is None:
        return
    res = await db.execute(select(User.name).where(User.id == roadmap.mentor_id))
    roadmap.mentor_name = res.scalar_one_or_none()
