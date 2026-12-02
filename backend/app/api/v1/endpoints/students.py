from __future__ import annotations
import uuid
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_, update
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.deps import CurrentUser
from app.core.permissions import Action, Scope, require_access, scope_for
from app.services.mentor_scope import require_student_access
from app.core.audit import log_change
from app.core.encryption import mask_iin, decrypt
from app.models.student import Student, DegreeLevel, IntakeSeason
from app.models.contract import Contract, PipelineStatus
from app.models.payment import PaymentType, PaymentStatus
from app.models.mentor_assignment import REQUIRED_ROLES, MentorAssignment, MentorRole
from app.models.guardian import Guardian
from app.models.confidential_note import ConfidentialNote, note_visible_to_role, student_note_visible_to_role
from app.models.complaint import Complaint, ComplaintStatus
from app.models.application import Application
from app.models.country_reference import CountryReference
from app.models.service import Service, ServiceStatus, ServiceType
from app.services.default_services import ensure_default_services
from app.services.student_purge import delete_stored_files, document_storage_paths, purge_student
from app.services import contract_finance
from app.core.config import settings
from app.services.student_work_status import load_work_statuses, resolve_work_status
from app.services.people_facets import build_people_index
from app.services.student_countries import (
    application_country_expr, canonical_country, is_known_country, primary_country_by_student,
)
from app.services.task_sla import SLA_TRACKED_STATUSES
from app.services.task_urgency import task_urgency
from app.models.document import Document
from app.models.communication_log import CommunicationLog
from app.services.pending_insights import needs_review_condition, needs_review
from app.models.pending_insight import InsightStatus, PendingInsight
from app.models.student_task import StudentTask, TaskStatus
from app.models.notification import Notification
from app.models.status_history import StatusHistory
from app.models.meeting import Meeting, MeetingStatus
from app.models.roadmap import Roadmap, RoadmapStatus, RoadmapTask, RoadmapItemStatus
from app.models.note_session import NoteSession
from app.models.student_note import StudentNote
from app.models.portfolio_progress import PortfolioProgress
from app.models.sync_status import SyncStatus
from app.models.telegram_chat_session import TelegramChatSession, TelegramSessionStatus
from app.models.telegram_message import TelegramMessage
from app.models.telegram_pairing_code import TelegramPairingCode
from app.models.intake_submission import IntakeSubmission
from app.models.access_request import AccessRequest
from app.models.notion_snapshot import NotionMatchStatus, NotionSnapshot
from app.models.user import User, UserRole
from app.schemas.student import StudentCreate, StudentUpdate

router = APIRouter(prefix="/students", tags=["students"])

# "Перепродление": контракт истекает через RENEWAL_THRESHOLD_DAYS дней.
# Предупреждаем МЗК заранее — за RENEWAL_WARNING_DAYS дней до порога, а не постфактум.
RENEWAL_THRESHOLD_DAYS = 500
RENEWAL_WARNING_DAYS = RENEWAL_THRESHOLD_DAYS - 30


def _parse_pipeline_status_filter(
    statuses_csv: str | None,
    legacy_status: str | None,
    operator: str,
) -> tuple[list[PipelineStatus], str]:
    """Validate the public filter once, before it reaches SQL.

    The CSV parameter is deliberate: Axios' default array encoding differs
    between versions, while a comma-separated value has one stable wire
    representation. ``pipeline_status`` remains accepted for old clients.
    """
    if operator not in {"is", "is_not"}:
        raise HTTPException(status_code=422, detail="Unknown pipeline status operator")

    raw_values = statuses_csv.split(",") if statuses_csv is not None else [legacy_status]
    values: list[PipelineStatus] = []
    invalid: list[str] = []
    for raw in raw_values:
        value = (raw or "").strip()
        if not value:
            continue
        try:
            parsed = PipelineStatus(value)
        except ValueError:
            invalid.append(value)
            continue
        if parsed not in values:
            values.append(parsed)
    if invalid:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown pipeline statuses: {', '.join(invalid)}",
        )
    return values, operator


class MergeStudentBody(BaseModel):
    target_student_id: uuid.UUID


def _timeline_item(
    *,
    item_id: uuid.UUID | str,
    at: datetime | None,
    kind: str,
    title: str | None,
    text: str | None = None,
    href: str | None = None,
    source: str | None = None,
    meta: dict | None = None,
) -> dict:
    return {
        "id": str(item_id),
        "at": at.isoformat() if at else None,
        "kind": kind,
        "title": title or "Событие",
        "text": text or "",
        "href": href,
        "source": source,
        "meta": meta or {},
    }


def _can_see_student(current_user, student_id: uuid.UUID, mentor_student_ids: set[uuid.UUID]) -> bool:
    """Видит ли роль всех студентов или только назначенных.

    Кому какой объём положен — объявлено в реестре (students/view), здесь
    только применяется. Раньше набор ролей был выписан ещё и тут, третьей
    копией того же правила.
    """
    if scope_for(resource="students", action=Action.view, role=current_user.role) is Scope.all:
        return True
    return student_id in mentor_student_ids


async def _get_mentor_student_ids(db: AsyncSession, user_id: uuid.UUID) -> set[uuid.UUID]:
    result = await db.execute(
        select(MentorAssignment.student_id).where(
            MentorAssignment.mentor_id == user_id,
            MentorAssignment.is_active == True,  # noqa: E712
        )
    )
    return {row[0] for row in result.all()}


async def _count(db: AsyncSession, stmt) -> int:
    result = await db.execute(stmt)
    return int(result.scalar() or 0)


async def _student_responsibles(
    db: AsyncSession,
    student_id: uuid.UUID,
    current_user_id: uuid.UUID,
) -> tuple[list[dict], bool, dict]:
    result = await db.execute(
        select(MentorAssignment)
        .options(selectinload(MentorAssignment.mentor))
        .where(MentorAssignment.student_id == student_id)
        .order_by(MentorAssignment.assigned_at.desc())
    )
    assignments = result.scalars().all()
    responsibles = [
        {
            "id": str(a.mentor_id),
            "assignment_id": str(a.id),
            "name": a.mentor.name if a.mentor else None,
            "role": a.role.value,
            "is_active": a.is_active,
            "assignment_status": a.assignment_status,
            "country_scope": a.country_scope,
            "functional_zone": a.functional_zone,
            "first_task_due_date": a.first_task_due_date.isoformat() if a.first_task_due_date else None,
        }
        for a in assignments
    ]
    is_mine = any(a.mentor_id == current_user_id and a.is_active for a in assignments)
    active_roles = {a.role.value for a in assignments if a.is_active and a.assignment_status == "active"}
    readiness = {
        "required_roles": list(REQUIRED_ROLES),
        "ready_roles": [role for role in REQUIRED_ROLES if role in active_roles],
        "missing_roles": [role for role in REQUIRED_ROLES if role not in active_roles],
        "is_ready": all(role in active_roles for role in REQUIRED_ROLES),
    }
    return responsibles, is_mine, readiness


def _compute_duplicate_pairs(students: list[dict]) -> list[dict]:
    """Чистый CPU-проход: нормализация один раз на студента (O(n)),
    телефоны — через словарь, имена — по предвычисленным сжатым словам.
    Вызывается в thread pool, чтобы не блокировать event loop."""
    import sys
    sys.path.insert(0, "/app") if "/app" not in sys.path else None
    from migration.transformers.normalize import squashed_words_match
    from app.services.access_requests import prepare_candidate_index

    # Та же нормализация, что у кандидатов в очереди заявок: пары, которые
    # находятся здесь, должны были всплыть ещё при одобрении заявки.
    students = prepare_candidate_index(students)

    def brief(s: dict) -> dict:
        return {"id": s["id"], "full_name": s["full_name"], "phone": s["phone"], "intake_year": s["intake_year"]}

    pairs = []
    seen: set[tuple[str, str]] = set()

    by_phone: dict[str, list[dict]] = {}
    for s in students:
        if s["_phone"]:
            by_phone.setdefault(s["_phone"], []).append(s)
    for bucket in by_phone.values():
        for i, a in enumerate(bucket):
            for b in bucket[i + 1:]:
                seen.add((a["id"], b["id"]))
                pairs.append({"reason": "phone", "a": brief(a), "b": brief(b)})

    for i, a in enumerate(students):
        for b in students[i + 1:]:
            if (a["id"], b["id"]) in seen:
                continue
            if squashed_words_match(a["_words"], b["_words"]):
                pairs.append({"reason": "name", "a": brief(a), "b": brief(b)})
    return pairs


@router.get("/duplicates")
async def find_duplicates(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    """Возможные дубли: совпадение телефона или транслит-совпадение ФИО.
    «Асель Иванова» и «Assel Ivanova» — скорее всего один человек."""
    require_access(current_user, "students", Action.manage)

    result = await db.execute(
        select(Student).where(Student.is_archived == False)  # noqa: E712
    )
    students = [
        {"id": str(s.id), "full_name": s.full_name, "phone": s.phone, "intake_year": s.intake_year}
        for s in result.scalars().all()
    ]

    import asyncio
    pairs = await asyncio.get_event_loop().run_in_executor(None, _compute_duplicate_pairs, students)
    return {"pairs": pairs, "total": len(pairs)}


@router.get("/facets")
async def student_facets(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    """Значения для фильтров списка — только те, что реально есть в данных,
    со счётчиком студентов по каждому."""
    active = Student.is_archived == False  # noqa: E712

    years_result = await db.execute(
        select(Student.intake_year, func.count())
        .where(active)
        .group_by(Student.intake_year)
        .order_by(Student.intake_year)
    )
    degrees_result = await db.execute(
        select(Student.degree_level, func.count())
        .where(active)
        .group_by(Student.degree_level)
    )
    status_students = (await db.execute(select(Student.id).where(active))).scalars().all()
    work_statuses = await load_work_statuses(db, status_students)
    status_counts = Counter(item["pipeline_status"] for item in work_statuses.values())
    # Страна в каноническом виде («южная корея», «Сеул» → «Корея»): иначе одна страна висит в
    # фильтре несколькими пунктами, а счётчики не сходятся с результатом фильтра.
    country = application_country_expr()
    countries_result = await db.execute(
        select(country, func.count(func.distinct(Application.student_id)))
        .select_from(Application)
        .join(Student, Student.id == Application.student_id)
        .where(active)
        .group_by(country)
        .order_by(func.count(func.distinct(Application.student_id)).desc())
    )

    return {
        "years": [{"value": str(y), "count": c} for y, c in years_result.all() if y],
        "degrees": [{"value": d.value, "count": c} for d, c in degrees_result.all() if d],
        "statuses": sorted(
            ({"value": status, "count": count} for status, count in status_counts.items()),
            key=lambda x: -x["count"],
        ),
        # Узнанные страны сначала, нераспознанные записи («пока не определились», ссылки) — в конце.
        "countries": sorted(
            ({"value": co, "count": c, "unknown": not is_known_country(co)} for co, c in countries_result.all() if co),
            key=lambda x: (x["unknown"], -x["count"]),
        ),
    }


@router.get("/people-facets")
async def student_people_facets(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    """Уникальные менторы и MZK-менеджеры для фильтров дашборда.
    Имена берутся из Notion-снэпшотов и канонизируются (транслит + сжатие),
    поэтому 'Aisulu'/'Aisulu (KG)' и 'Aruzhan'/'Аружан' не двоятся."""
    index = await build_people_index(db)
    return {
        "mentors": [{**item, "user_id": str(index.confirmed_links[item["key"]]) if item["key"] in index.confirmed_links else None} for item in index.mentor_facets()],
        "managers": [{**item, "user_id": str(index.confirmed_links[item["key"]]) if item["key"] in index.confirmed_links else None} for item in index.manager_facets()],
    }


class PersonLinkBody(BaseModel):
    notion_key: str
    user_id: uuid.UUID | None = None


@router.get("/people-links")
async def person_links(db: Annotated[AsyncSession, Depends(get_db)], current_user: CurrentUser):
    require_access(current_user, "students", Action.manage)
    from app.services.people_facets import canon_person
    index = await build_people_index(db)
    users = (await db.execute(select(User).where(
        User.role.in_([UserRole.admin, UserRole.mzk_manager, UserRole.academic_head, UserRole.mentor]),
        User.is_active == True).order_by(User.name))).scalars().all()  # noqa: E712
    labels = {**index.mentor_labels, **index.manager_labels}
    rows = []
    for key, label in sorted(labels.items(), key=lambda item: item[1].casefold()):
        candidates = [str(u.id) for u in users if canon_person(u.name) == key]
        if not candidates and key:
            # В Notion пишут коротко («Амина», «Bibinur»), аккаунт — полным именем.
            # Подсказываем, только если первое имя есть ровно у одного сотрудника.
            first = key.split()[0]
            candidates = [str(u.id) for u in users if first in canon_person(u.name).split()]
        student_ids = index.mentor_students.get(key, set()) | index.manager_students.get(key, set())
        rows.append({"key": key, "label": label, "count": len(student_ids),
            "user_id": str(index.confirmed_links[key]) if key in index.confirmed_links else None,
            "suggested_user_id": candidates[0] if len(candidates) == 1 else None,
            "student_ids": sorted(map(str, student_ids))})
    return {"items": rows, "users": [{"id": str(u.id), "name": u.name} for u in users]}


@router.put("/people-links")
async def confirm_person_link(body: PersonLinkBody, db: Annotated[AsyncSession, Depends(get_db)], current_user: CurrentUser):
    require_access(current_user, "students", Action.manage)
    from app.models.notion_person_link import NotionPersonLink
    index = await build_people_index(db)
    if body.notion_key not in index.mentor_labels and body.notion_key not in index.manager_labels:
        raise HTTPException(status_code=422, detail="Имя Notion не найдено в связанных карточках")
    link = await db.get(NotionPersonLink, body.notion_key, with_for_update=True)
    old = str(link.user_id) if link else None
    if body.user_id is None:
        if link:
            await db.delete(link)
    else:
        user = await db.get(User, body.user_id)
        if not user or not user.is_active or user.role == UserRole.student:
            raise HTTPException(status_code=422, detail="Выберите действующего сотрудника")
        if link is None:
            link = NotionPersonLink(notion_key=body.notion_key, user_id=body.user_id)
            db.add(link)
        link.user_id = body.user_id
        link.confirmed_by = current_user.id
        link.confirmed_at = datetime.now(timezone.utc)
    await log_change(db, "user", body.user_id or current_user.id,
        "notion_person_link:" + body.notion_key, old, str(body.user_id) if body.user_id else None,
        str(current_user.id))
    await db.commit()
    return {"ok": True}


@router.post("/{student_id}/merge")
async def merge_student(
    student_id: uuid.UUID,
    body: MergeStudentBody,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    require_access(current_user, "students", Action.manage)

    if student_id == body.target_student_id:
        raise HTTPException(status_code=400, detail="Нельзя соединить студента сам с собой")

    source = await db.get(Student, student_id)
    target = await db.get(Student, body.target_student_id)
    if not source or not target:
        raise HTTPException(status_code=404, detail="Студент не найден")
    if source.is_archived:
        raise HTTPException(status_code=400, detail="Источник уже архивирован")
    if target.is_archived:
        raise HTTPException(status_code=400, detail="Нельзя соединять в архивированного студента")
    if source.user_id and target.user_id and source.user_id != target.user_id:
        # Два разных аккаунта на одного человека — решать, какой оставить,
        # должен админ: молча выбросив один, мы отняли бы у кого-то вход.
        raise HTTPException(
            status_code=409,
            detail="У обеих карточек есть кабинет студента — сначала отвяжите один из них",
        )

    now = datetime.now(timezone.utc)

    def norm(value: str | None) -> str:
        return " ".join(str(value or "").strip().lower().split())

    def copy_if_empty(field: str) -> None:
        source_val = getattr(source, field)
        target_val = getattr(target, field)
        if (target_val is None or target_val == "" or target_val == 0) and source_val not in (None, "", 0):
            setattr(target, field, source_val)

    copy_if_empty("city")
    copy_if_empty("age")
    copy_if_empty("specialty")
    copy_if_empty("group_direction")
    copy_if_empty("additional_sphere")
    copy_if_empty("gpa")
    copy_if_empty("achievements_text")
    copy_if_empty("budget_per_year")
    copy_if_empty("transcript_resume_url")
    copy_if_empty("intake_season")

    # Keep the main card stable: only backfill obvious gaps from the duplicate.
    if not target.full_name.strip():
        target.full_name = source.full_name
    if not target.phone.strip():
        target.phone = source.phone
    if target.intake_year is None:
        target.intake_year = source.intake_year
    if target.degree_level is None:
        target.degree_level = source.degree_level

    moved_counts: Counter[str] = Counter()

    # Move one-to-many operational links.
    for model, label in [
        (Contract, "contracts"),
        (Guardian, "guardians"),
        (ConfidentialNote, "confidential_notes"),
        (StudentTask, "student_tasks"),
        (Document, "documents"),
        (CommunicationLog, "communication_logs"),
        (PendingInsight, "pending_insights"),
        (NoteSession, "note_sessions"),
        (StudentNote, "notes"),
        (SyncStatus, "sync_status"),
        (TelegramChatSession, "telegram_chat_sessions"),
        (TelegramPairingCode, "telegram_pairing_codes"),
        (IntakeSubmission, "intake_submissions"),
        (NotionSnapshot, "notion_snapshots"),
    ]:
        result = await db.execute(
            update(model)
            .where(getattr(model, "student_id") == source.id)
            .values(student_id=target.id)
        )
        moved_counts[label] += result.rowcount or 0

    source_portfolio = (await db.execute(
        select(PortfolioProgress).where(PortfolioProgress.student_id == source.id)
    )).scalar_one_or_none()
    # target.portfolio_progress трогать нельзя: лениво грузить связь в async-сессии
    # нельзя (MissingGreenlet) — читаем явным запросом
    target_portfolio = (await db.execute(
        select(PortfolioProgress).where(PortfolioProgress.student_id == target.id)
    )).scalar_one_or_none()
    if source_portfolio and target_portfolio is None:
        source_portfolio.student_id = target.id
        moved_counts["portfolio_progress"] += 1

    # Услуги дедуплицируем по типу: у обоих студентов уже есть полный
    # стандартный набор (ensure_default_services), поэтому слепой перенос
    # давал бы 12 строк вместо 6 — тот самый «список дважды» в карточке.
    # Из дубликата забираем только те поля, которых нет у цели, и удаляем его.
    target_services_result = await db.execute(select(Service).where(Service.student_id == target.id))
    target_services = {svc.service_type: svc for svc in target_services_result.scalars().all()}

    source_services_result = await db.execute(
        select(Service).where(Service.student_id == source.id).order_by(Service.created_at, Service.id)
    )
    for svc in source_services_result.scalars().all():
        existing = target_services.get(svc.service_type)
        if existing is None:
            svc.student_id = target.id
            target_services[svc.service_type] = svc
            moved_counts["services"] += 1
            continue

        # included=True — осмысленный выбор менеджера, он не должен потеряться.
        if svc.included and not existing.included:
            existing.included = True
        if existing.status == ServiceStatus.not_started and svc.status != ServiceStatus.not_started:
            existing.status = svc.status
        for field in (
            "contract_id",
            "result",
            "assigned_mentor_id",
            "deadline",
            "notes",
            "portfolio_directions_count",
            "portfolio_directions_types",
            "proforientation_specialty",
        ):
            if getattr(existing, field) in (None, "") and getattr(svc, field) not in (None, ""):
                setattr(existing, field, getattr(svc, field))
        await db.delete(svc)
        moved_counts["services_merged"] += 1

    # Merge applications with a simple dedupe by country; keep one primary.
    target_apps_result = await db.execute(select(Application).where(Application.student_id == target.id))
    target_apps = target_apps_result.scalars().all()
    target_country_keys = {norm(app.country) for app in target_apps}
    target_has_primary = any(app.is_primary for app in target_apps)

    source_apps_result = await db.execute(
        select(Application).where(Application.student_id == source.id).order_by(Application.id)
    )
    for app in source_apps_result.scalars().all():
        key = norm(app.country)
        if key in target_country_keys:
            continue
        if app.is_primary and target_has_primary:
            app.is_primary = False
        elif app.is_primary:
            target_has_primary = True
        app.student_id = target.id
        target_country_keys.add(key)
        moved_counts["applications"] += 1

    # Mentor assignments can collide for the same mentor/role/scope; skip exact duplicates.
    target_assignments_result = await db.execute(
        select(MentorAssignment).where(MentorAssignment.student_id == target.id)
    )
    assignment_keys = {
        (a.mentor_id, a.role.value, norm(a.country_scope), a.is_active)
        for a in target_assignments_result.scalars().all()
    }
    source_assignments_result = await db.execute(
        select(MentorAssignment).where(MentorAssignment.student_id == source.id)
    )
    for assignment in source_assignments_result.scalars().all():
        key = (assignment.mentor_id, assignment.role.value, norm(assignment.country_scope), assignment.is_active)
        if key in assignment_keys:
            continue
        assignment.student_id = target.id
        assignment_keys.add(key)
        moved_counts["mentor_assignments"] += 1

    # Подсказки-кандидаты в инбоксах не должны указывать на архивируемый дубль
    for model in (IntakeSubmission, NotionSnapshot, AccessRequest):
        await db.execute(
            update(model)
            .where(getattr(model, "suggested_student_id") == source.id)
            .values(suggested_student_id=target.id)
        )

    # Кабинет студента переезжает на основную карточку. Без этого дубль,
    # заведённый из заявки на доступ, уносил вход с собой в архив: студент
    # продолжал видеть архивную карточку, а у основной кабинета не было.
    if source.user_id and target.user_id is None:
        portal_user_id = source.user_id
        source.user_id = None
        # user_id уникален — сначала освободить, потом занять.
        await db.flush()
        target.user_id = portal_user_id
        moved_counts["portal_access"] += 1

    source.is_archived = True
    source.updated_at = now
    target.updated_at = now

    await log_change(
        db,
        "student",
        target.id,
        "merged_from",
        str(source.id),
        source.full_name,
        str(current_user.id),
        "manual_merge",
    )
    await log_change(
        db,
        "student",
        source.id,
        "merged_into",
        None,
        str(target.id),
        str(current_user.id),
        "manual_merge",
    )

    await db.commit()
    return {
        "ok": True,
        "source_student_id": str(source.id),
        "target_student_id": str(target.id),
        "moved": dict(moved_counts),
    }


@router.get("")
async def list_students(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
    search: str | None = None,
    pipeline_status: str | None = None,
    pipeline_statuses: str | None = None,
    pipeline_status_operator: str = Query("is", pattern="^(is|is_not)$"),
    intake_year: int | None = None,
    degree_level: str | None = None,
    mzk_manager_id: uuid.UUID | None = None,
    lead_mentor_id: uuid.UUID | None = None,
    country: str | None = None,
    country_primary_only: bool = False,
    mentor_id: uuid.UUID | None = None,
    mentor_name: str | None = None,
    mzk_name: str | None = None,
    missing_role: str | None = None,
    service_type: str | None = None,
    scope: str = Query("all", pattern="^(all|mine|assigned|unassigned)$"),
    assignment_role: str | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=2000),
    intake_years: str | None = None,
    degrees: str | None = None,
    countries: str | None = None,
    responsible_ids: str | None = None,
    responsible_names: str | None = None,
    assignment_roles: str | None = None,
    service_types: str | None = None,
    notion_link: str | None = Query(None, pattern="^(linked|unlinked)$"),
    created_from: date | None = None,
    created_to: date | None = None,
):
    from app.models.application import Application

    # Менторы/менеджеры хранятся текстом в Notion-снэпшотах — индекс даёт и
    # канон-фильтры (mentor_name/mzk_name), и имена для карточек.
    people = await build_people_index(db)

    query = select(Student).where(Student.is_archived == False)  # noqa: E712

    # Фильтр по канон-ключу ментора/менеджера (пересечение, если оба заданы).
    if mentor_name or mzk_name:
        allowed: set[uuid.UUID] | None = None
        if mentor_name:
            allowed = set(people.mentor_students.get(mentor_name, set()))
        if mzk_name:
            mgr_ids = set(people.manager_students.get(mzk_name, set()))
            allowed = mgr_ids if allowed is None else (allowed & mgr_ids)
        query = query.where(Student.id.in_(allowed or set()))

    if scope == "mine":
        query = query.join(
            MentorAssignment,
            MentorAssignment.student_id == Student.id,
        ).where(
            MentorAssignment.mentor_id == current_user.id,
            MentorAssignment.is_active == True,  # noqa: E712
        )
        if assignment_role:
            try:
                query = query.where(MentorAssignment.role == MentorRole(assignment_role))
            except ValueError:
                raise HTTPException(status_code=422, detail=f"Unknown assignment role: {assignment_role}")
    elif scope == "unassigned":
        assigned_subquery = select(MentorAssignment.student_id).where(
            MentorAssignment.is_active == True,  # noqa: E712
        )
        query = query.where(Student.id.not_in(assigned_subquery))
    elif scope == "assigned":
        assigned_subquery = select(MentorAssignment.student_id).where(
            MentorAssignment.is_active == True,  # noqa: E712
        )
        query = query.where(Student.id.in_(assigned_subquery))

    if search:
        search_conditions = [
            Student.full_name.ilike(f"%{search}%"),
            Student.phone.ilike(f"%{search}%"),
        ]
        # Телефон ищем по цифрам: «8 906…» должен находить «+7906…».
        # Последние 10 цифр — номер без кода страны и без 8/+7.
        digits = re.sub(r"\D", "", search)
        if len(digits) >= 7:
            search_conditions.append(
                func.regexp_replace(Student.phone, r"\D", "", "g").like(f"%{digits[-10:]}%")
            )
        query = query.where(or_(*search_conditions))

    def csv(value):
        return list(dict.fromkeys(part.strip() for part in (value or "").split(",") if part.strip()))

    def enums(value, enum):
        try:
            return [enum(part) for part in csv(value)]
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Unknown filter value: {exc}")

    years = csv(intake_years) or ([str(intake_year)] if intake_year else [])
    if years:
        try:
            query = query.where(Student.intake_year.in_([int(y) for y in years]))
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid intake years")
    selected_degrees = enums(degrees or degree_level, DegreeLevel)
    if selected_degrees:
        query = query.where(Student.degree_level.in_(selected_degrees))

    work_statuses = await load_work_statuses(db)
    selected_statuses, status_operator = _parse_pipeline_status_filter(
        pipeline_statuses, pipeline_status, pipeline_status_operator
    )
    if selected_statuses:
        selected = {status.value for status in selected_statuses}
        # Resolve first, then filter; missing contracts and duplicate Notion links
        # follow exactly the same policy as list rows and distribution.
        matching = {sid for sid, item in work_statuses.items() if item["pipeline_status"] in selected}
        if "no_status" in selected:
            condition = or_(Student.id.in_(matching), Student.id.not_in(set(work_statuses)))
        else:
            condition = Student.id.in_(matching)
        query = query.where(condition if status_operator == "is" else ~condition)

    if notion_link:
        # «Есть в Notion» = ровно та же связь, что видит карточка и сверка.
        linked_ids = select(NotionSnapshot.student_id).where(
            NotionSnapshot.status == NotionMatchStatus.linked, NotionSnapshot.student_id.is_not(None))
        query = query.where(Student.id.in_(linked_ids) if notion_link == "linked" else Student.id.not_in(linked_ids))
    if created_from:
        query = query.where(Student.created_at >= datetime.combine(created_from, time.min, tzinfo=timezone.utc))
    if created_to:
        query = query.where(Student.created_at < datetime.combine(created_to + timedelta(days=1), time.min, tzinfo=timezone.utc))

    selected_countries = csv(countries) or ([country] if country else [])
    if selected_countries:
        # Точное совпадение канонического названия — то же, что считает /facets.
        wanted = {canonical_country(value) for value in selected_countries}
        by_country = select(Application.student_id).where(application_country_expr().in_(wanted))
        if country_primary_only:
            by_country = by_country.where(Application.is_primary == True)  # noqa: E712
        query = query.where(Student.id.in_(by_country))

    selected_services = enums(service_types or service_type, ServiceType)
    if selected_services:
        query = query.where(Student.id.in_(select(Service.student_id).where(
            Service.service_type.in_(selected_services), Service.included == True)))  # noqa: E712

    ids = csv(responsible_ids) or ([str(mentor_id)] if mentor_id else [])
    roles = enums(assignment_roles or assignment_role, MentorRole)
    # Legacy Lead selector means the team's lead too; it must agree with its column.
    if lead_mentor_id:
        ids = [str(lead_mentor_id)]
        roles = [MentorRole.lead]
    if mzk_manager_id:
        ids = [str(mzk_manager_id)]
        roles = [MentorRole.mzk]
    names = csv(responsible_names)
    if roles:
        ids += [str(people.confirmed_links[name]) for name in names if name in people.confirmed_links]
    if ids or roles:
        try:
            user_ids = [uuid.UUID(value) for value in ids]
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid responsible ID")
        by_person = select(MentorAssignment.student_id).where(
            MentorAssignment.is_active == True,  # noqa: E712
            MentorAssignment.mentor_id.is_not(None),
            MentorAssignment.assignment_status != "required")
        if names and roles and not user_ids:
            by_person = by_person.where(False)
        if user_ids:
            by_person = by_person.where(MentorAssignment.mentor_id.in_(user_ids))
        if roles:
            by_person = by_person.where(MentorAssignment.role.in_(roles))
        named_ids = set()
        # Only confirmed person links extend account searches into Notion.
        for user_id in user_ids:
            named_ids.update(people.linked_user_students.get(user_id, set()))
        if roles:
            named_ids = set()  # Free-text Notion roles are not team-role evidence.
        for name in names if not roles else []:
            named_ids.update(people.mentor_students.get(name, set()))
            named_ids.update(people.manager_students.get(name, set()))
        query = query.where(or_(Student.id.in_(by_person), Student.id.in_(named_ids)))
    elif responsible_names:
        named_ids = set()
        for name in csv(responsible_names):
            named_ids.update(people.mentor_students.get(name, set()))
            named_ids.update(people.manager_students.get(name, set()))
        query = query.where(Student.id.in_(named_ids))

    if missing_role:
        # «Кого забыли назначить на эту роль» — колонка «Без ответственного» на
        # доске распределения. Плейсхолдеры (assignment_status='required',
        # mentor_id IS NULL) ответственным не считаются: они и создаются как
        # напоминание, что назначить некого.
        try:
            missing_role_enum = MentorRole(missing_role)
        except ValueError:
            raise HTTPException(status_code=422, detail=f"Unknown assignment role: {missing_role}")
        has_role = select(MentorAssignment.student_id).where(
            MentorAssignment.role == missing_role_enum,
            MentorAssignment.is_active == True,  # noqa: E712
            MentorAssignment.assignment_status != "required",
            MentorAssignment.mentor_id.is_not(None),
        )
        query = query.where(Student.id.not_in(has_role))

    count_query = select(func.count()).select_from(query.distinct().subquery())
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    query = query.order_by(Student.full_name).offset((page - 1) * size).limit(size).distinct()
    result = await db.execute(query)
    students = result.scalars().all()

    # Страна для карточек дашборда — основная заявка (fallback: любая). Правило
    # вынесено в сервис: его же читает доска распределения, и своя копия здесь
    # означала бы, что фильтр «страна» на двух экранах находит разных учеников.
    student_ids = [s.id for s in students]
    country_map = await primary_country_by_student(db, student_ids)
    # Блок F (ОС 30/07): полный список стран студента с флагом is_primary —
    # разделение main/доп. уже есть в данных (Application.is_primary), просто
    # не было отдано наружу (country_map схлопывал до одной строки).
    countries_by_student: dict[uuid.UUID, list[dict]] = {}
    # Колонка «Оффер» и виды «С оффером» / «Без оффера» (16.11.2026): заявки в
    # статусе «Оффер»/«Зачислен» и день последней отметки оффера.
    offers_by_student: dict[uuid.UUID, list[dict]] = {}
    offer_day_by_student: dict = {}
    if student_ids:
        from app.services import finance_desk as _fd
        from app.services.admission_guard import GUARDED_STATUSES
        for sid, uni, app_country, st in (await db.execute(
            select(Application.student_id, Application.university, Application.country, Application.submission_status)
            .where(Application.student_id.in_(student_ids), Application.submission_status.in_(tuple(GUARDED_STATUSES)))
            .order_by(Application.is_primary.desc(), Application.id)
        )).all():
            offers_by_student.setdefault(sid, []).append({"university": uni, "country": app_country, "status": st.value})
        offer_day_by_student = await _fd.offer_days(db, set(offers_by_student))
    if student_ids:
        app_result = await db.execute(
            select(Application.student_id, Application.country, Application.is_primary)
            .where(Application.student_id.in_(student_ids))
            .order_by(Application.is_primary.desc(), Application.id)
        )
        distinct_country_names: set[str] = set()
        for sid, app_country, is_primary in app_result.all():
            if app_country:
                countries_by_student.setdefault(sid, []).append(
                    # canonical — по нему фильтр и счётчики «Страны» (как /facets и серверный фильтр).
                    {"country": app_country, "is_primary": is_primary, "canonical": canonical_country(app_country)}
                )
                distinct_country_names.add(app_country)

        # Application.country — свободный текст, связи с CountryReference нет
        # (см. § 2.6 плана). Матчим по точному имени best-effort: не найдено —
        # просто нет флага, а не ошибка.
        flag_by_country: dict[str, dict] = {}
        if distinct_country_names:
            flag_result = await db.execute(
                select(CountryReference.country_name, CountryReference.flag_emoji, CountryReference.flag_url)
                .where(CountryReference.country_name.in_(distinct_country_names))
            )
            for name, emoji, url in flag_result.all():
                flag_by_country[name] = {"flag_emoji": emoji, "flag_url": url}
        for entries in countries_by_student.values():
            for entry in entries:
                flags = flag_by_country.get(entry["country"], {})
                entry["flag_emoji"] = flags.get("flag_emoji", "")
                entry["flag_url"] = flags.get("flag_url", "")

    # Батч-запросы вместо N+1: раньше здесь был цикл с ~14 отдельными запросами
    # к БД на каждого студента (до ~28000 запросов при size=2000, из-за чего
    # ответ мог занимать десятки секунд). Теперь один запрос на каждую связь
    # сразу по всем student_ids текущей страницы — по тому же принципу, что и
    # у country_map выше.
    contracts_by_student: dict[uuid.UUID, Contract] = {}
    if student_ids:
        contracts_result = await db.execute(
            select(Contract)
            .options(selectinload(Contract.mzk_manager))
            .where(Contract.student_id.in_(student_ids))
            .order_by(Contract.student_id, Contract.created_at.desc(), Contract.id.desc())
        )
        for c in contracts_result.scalars().all():
            contracts_by_student.setdefault(c.student_id, c)

    assignments_by_student: dict[uuid.UUID, list[MentorAssignment]] = defaultdict(list)
    if student_ids:
        assignments_result = await db.execute(
            select(MentorAssignment)
            .options(selectinload(MentorAssignment.mentor))
            .where(MentorAssignment.student_id.in_(student_ids))
            .order_by(MentorAssignment.student_id, MentorAssignment.assigned_at.desc())
        )
        for a in assignments_result.scalars().all():
            assignments_by_student[a.student_id].append(a)

    services_by_student: dict[uuid.UUID, list[dict]] = defaultdict(list)
    if student_ids:
        services_result = await db.execute(
            select(Service, User.name)
            .join(User, User.id == Service.assigned_mentor_id, isouter=True)
            .where(Service.student_id.in_(student_ids), Service.included == True)  # noqa: E712
            .order_by(Service.student_id, Service.service_type)
        )
        for service, mentor_name in services_result.all():
            services_by_student[service.student_id].append({
                "id": str(service.id),
                "service_type": service.service_type.value,
                "status": service.status.value,
                "assigned_mentor_id": str(service.assigned_mentor_id) if service.assigned_mentor_id else None,
                "assigned_staff_id": str(service.assigned_mentor_id) if service.assigned_mentor_id else None,
                "assigned_mentor_name": mentor_name,
                "deadline": service.deadline.isoformat() if service.deadline else None,
            })

    roadmap_by_student: dict[uuid.UUID, Roadmap] = {}
    if student_ids:
        roadmap_result = await db.execute(
            select(Roadmap)
            .where(Roadmap.student_id.in_(student_ids), Roadmap.status == RoadmapStatus.active)
            .order_by(Roadmap.student_id, Roadmap.created_at.desc())
        )
        for r in roadmap_result.scalars().all():
            roadmap_by_student.setdefault(r.student_id, r)

    roadmap_tasks_total_by_roadmap: dict[uuid.UUID, int] = {}
    roadmap_tasks_done_by_roadmap: dict[uuid.UUID, int] = {}
    roadmap_ids = [r.id for r in roadmap_by_student.values()]
    if roadmap_ids:
        totals_result = await db.execute(
            select(RoadmapTask.roadmap_id, func.count())
            .where(RoadmapTask.roadmap_id.in_(roadmap_ids), RoadmapTask.deleted_at.is_(None))
            .group_by(RoadmapTask.roadmap_id)
        )
        roadmap_tasks_total_by_roadmap = dict(totals_result.all())
        done_result = await db.execute(
            select(RoadmapTask.roadmap_id, func.count())
            .where(
                RoadmapTask.roadmap_id.in_(roadmap_ids),
                RoadmapTask.deleted_at.is_(None),
                RoadmapTask.status == RoadmapItemStatus.done,
            )
            .group_by(RoadmapTask.roadmap_id)
        )
        roadmap_tasks_done_by_roadmap = dict(done_result.all())

    open_tasks_by_student: dict[uuid.UUID, int] = {}
    overdue_task_student_ids: set[uuid.UUID] = set()
    if student_ids:
        open_tasks_result = await db.execute(
            select(StudentTask.student_id, func.count())
            .where(
                StudentTask.student_id.in_(student_ids),
                StudentTask.status.in_(SLA_TRACKED_STATUSES),
            )
            .group_by(StudentTask.student_id)
        )
        open_tasks_by_student = dict(open_tasks_result.all())

        # Отсюда растёт has_overdue_tasks и фильтр «Контроль работы →
        # просроченные задачи». По status == open набор терял ровно худшие
        # случаи: задачу, которую фоновый цикл уже перевёл в overdue и за
        # которую уже начислена санкция. МЗК не видел тех, ради кого смотрит.
        due_tasks_result = await db.execute(
            select(StudentTask.student_id, StudentTask.due_date, StudentTask.status).where(
                StudentTask.student_id.in_(student_ids),
                StudentTask.status.in_(SLA_TRACKED_STATUSES),
                StudentTask.due_date.is_not(None),
            )
        )
        for sid, due_date, status in due_tasks_result.all():
            if task_urgency(due_date, status.value) != "none":
                overdue_task_student_ids.add(sid)

    open_complaint_student_ids: set[uuid.UUID] = set()
    if student_ids:
        open_complaints_result = await db.execute(
            select(Complaint.student_id).where(
                Complaint.student_id.in_(student_ids),
                Complaint.status.in_((ComplaintStatus.new, ComplaintStatus.in_progress)),
            )
        )
        open_complaint_student_ids = {row[0] for row in open_complaints_result.all()}

    next_meeting_by_student: dict[uuid.UUID, Meeting] = {}
    if student_ids:
        next_meeting_result = await db.execute(
            select(Meeting)
            .where(
                Meeting.student_id.in_(student_ids),
                Meeting.status == MeetingStatus.scheduled,
                Meeting.ends_at >= datetime.now(timezone.utc),
            )
            .order_by(Meeting.student_id, Meeting.starts_at.asc())
        )
        for m in next_meeting_result.scalars().all():
            next_meeting_by_student.setdefault(m.student_id, m)

    telegram_session_by_student: dict[uuid.UUID, TelegramChatSession] = {}
    if student_ids:
        telegram_session_result = await db.execute(
            select(TelegramChatSession)
            .where(
                TelegramChatSession.student_id.in_(student_ids),
                TelegramChatSession.status == TelegramSessionStatus.active,
            )
            .order_by(TelegramChatSession.student_id, TelegramChatSession.opened_at.desc())
        )
        for t in telegram_session_result.scalars().all():
            telegram_session_by_student.setdefault(t.student_id, t)

    telegram_pending_by_student: dict[uuid.UUID, int] = {}
    if student_ids:
        telegram_pending_result = await db.execute(
            select(PendingInsight.student_id, func.count())
            .where(
                PendingInsight.student_id.in_(student_ids),
                PendingInsight.status == InsightStatus.pending,
                PendingInsight.source_telegram_message_id.is_not(None),
                needs_review_condition(),
            )
            .group_by(PendingInsight.student_id)
        )
        telegram_pending_by_student = dict(telegram_pending_result.all())

    documents_unverified_by_student: dict[uuid.UUID, int] = {}
    if student_ids:
        docs_unverified_result = await db.execute(
            select(Document.student_id, func.count())
            .where(Document.student_id.in_(student_ids), Document.is_verified == False)  # noqa: E712
            .group_by(Document.student_id)
        )
        documents_unverified_by_student = dict(docs_unverified_result.all())

    comm_last_by_student: dict[uuid.UUID, tuple] = {}
    if student_ids:
        comm_last_result = await db.execute(
            select(CommunicationLog.student_id, CommunicationLog.source, CommunicationLog.created_at)
            .where(CommunicationLog.student_id.in_(student_ids))
            .order_by(CommunicationLog.student_id, CommunicationLog.created_at.desc())
        )
        for sid, source, created_at in comm_last_result.all():
            comm_last_by_student.setdefault(sid, (source, created_at))

    active_session_ids = [t.id for t in telegram_session_by_student.values()]
    telegram_last_by_session: dict[uuid.UUID, datetime] = {}
    if active_session_ids:
        telegram_msg_result = await db.execute(
            select(TelegramMessage.session_id, func.max(TelegramMessage.created_at))
            .where(TelegramMessage.session_id.in_(active_session_ids))
            .group_by(TelegramMessage.session_id)
        )
        telegram_last_by_session = dict(telegram_msg_result.all())

    meeting_last_by_student: dict[uuid.UUID, datetime] = {}
    if student_ids:
        meeting_last_result = await db.execute(
            select(Meeting.student_id, func.max(Meeting.starts_at))
            .where(Meeting.student_id.in_(student_ids), Meeting.status == MeetingStatus.completed)
            .group_by(Meeting.student_id)
        )
        meeting_last_by_student = dict(meeting_last_result.all())

    items = []
    for s in students:
        contract = contracts_by_student.get(s.id)
        days_in_work = None
        pipeline_status_val = None
        if contract:
            if contract.signed_date:
                days_in_work = (date.today() - contract.signed_date).days
            pipeline_status_val = contract.pipeline_status.value if contract.pipeline_status else None

        risk_category = None
        if pipeline_status_val == "suspended":
            risk_category = "suspended"
        elif pipeline_status_val == "paused":
            risk_category = "paused"
        elif days_in_work is not None and days_in_work >= RENEWAL_WARNING_DAYS:
            risk_category = "renewal"

        assignments = assignments_by_student.get(s.id, [])
        responsibles = [
            {
                "id": str(a.mentor_id),
                "assignment_id": str(a.id),
                "name": a.mentor.name if a.mentor else None,
                "role": a.role.value,
                "is_active": a.is_active,
            }
            for a in assignments
        ]
        is_mine = any(a.mentor_id == current_user.id and a.is_active for a in assignments)

        # Имя МЗК: сначала активное назначение (источник истины — его пишет
        # распределение), потом поле договора, потом текстовая метка из Notion.
        # До этого читался только договор, поэтому назначенный через общую базу
        # МЗК в колонке не появлялся — тот же разрыв, что ломал фильтр.
        mzk_from_assignment = next(
            (
                a.mentor.name
                for a in assignments
                if a.role == MentorRole.mzk
                and a.is_active
                and a.assignment_status != "required"
                and a.mentor
            ),
            None,
        )

        service_items = services_by_student.get(s.id, [])
        service_status_counts = Counter(item["status"] for item in service_items)

        active_roadmap = roadmap_by_student.get(s.id)
        roadmap_progress = None
        roadmap_tasks_total = 0
        roadmap_tasks_done = 0
        if active_roadmap:
            roadmap_tasks_total = roadmap_tasks_total_by_roadmap.get(active_roadmap.id, 0)
            roadmap_tasks_done = roadmap_tasks_done_by_roadmap.get(active_roadmap.id, 0)
            roadmap_progress = round((roadmap_tasks_done / roadmap_tasks_total) * 100) if roadmap_tasks_total else 0

        open_tasks_count = open_tasks_by_student.get(s.id, 0)
        next_meeting = next_meeting_by_student.get(s.id)
        telegram_session = telegram_session_by_student.get(s.id)
        telegram_pending = telegram_pending_by_student.get(s.id, 0)
        documents_unverified = documents_unverified_by_student.get(s.id, 0)

        last_contact: dict | None = None
        comm_last = comm_last_by_student.get(s.id)
        if comm_last:
            last_contact = {"source": comm_last[0].value, "at": comm_last[1].isoformat()}

        telegram_last = telegram_last_by_session.get(telegram_session.id) if telegram_session else None
        if telegram_last and (last_contact is None or telegram_last > datetime.fromisoformat(last_contact["at"])):
            last_contact = {"source": "telegram", "at": telegram_last.isoformat()}

        meeting_last = meeting_last_by_student.get(s.id)
        if meeting_last and (last_contact is None or meeting_last > datetime.fromisoformat(last_contact["at"])):
            last_contact = {"source": "meeting", "at": meeting_last.isoformat()}

        items.append({
            "id": str(s.id),
            "full_name": s.full_name,
            "phone": s.phone,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "city": s.city,
            "degree_level": s.degree_level.value,
            "intake_year": s.intake_year,
            **work_statuses.get(s.id, resolve_work_status(pipeline_status_val)),
            "days_in_work": days_in_work,
            "risk_category": risk_category,
            "is_mine": is_mine,
            "country": country_map.get(s.id),
            "countries": countries_by_student.get(s.id, []),
            "offers": offers_by_student.get(s.id, []),
            "offer_date": offer_day_by_student[s.id].isoformat() if s.id in offer_day_by_student else None,
            "mentors": people.student_mentor_labels.get(s.id, []),
            "notion_people_keys": [key for key in people.mentor_students.keys() | people.manager_students.keys() if s.id in people.mentor_students.get(key, set()) or s.id in people.manager_students.get(key, set())],
            "notion_responsible_ids": [str(uid) for uid, ids in people.linked_user_students.items() if s.id in ids],
            "mzk_manager_name": (
                mzk_from_assignment
                or (contract.mzk_manager.name if contract and contract.mzk_manager else None)
                or people.student_manager_label.get(s.id)
            ),
            "responsibles": responsibles,
            "responsible_count": len([r for r in responsibles if r["is_active"]]),
            "services_summary": {
                "total": len(service_items),
                "in_progress": service_status_counts.get(ServiceStatus.in_progress.value, 0),
                "scheduled": service_status_counts.get(ServiceStatus.scheduled.value, 0),
                "completed": service_status_counts.get(ServiceStatus.completed.value, 0),
                "items": service_items,
            },
            "has_portal_access": bool(s.user_id),
            "roadmap": {
                "id": str(active_roadmap.id) if active_roadmap else None,
                "name": active_roadmap.name if active_roadmap else None,
                "progress": roadmap_progress,
                "tasks_total": roadmap_tasks_total,
                "tasks_done": roadmap_tasks_done,
            },
            "open_tasks_count": open_tasks_count,
            "has_overdue_tasks": s.id in overdue_task_student_ids,
            "has_open_complaints": s.id in open_complaint_student_ids,
            "next_meeting": (
                {
                    "id": str(next_meeting.id),
                    "title": next_meeting.title,
                    "starts_at": next_meeting.starts_at.isoformat(),
                }
                if next_meeting else None
            ),
            "telegram": {
                "linked": bool(telegram_session),
                "chat_id": str(telegram_session.chat_id) if telegram_session else None,
                "pending_signals": telegram_pending,
            },
            "documents_unverified": documents_unverified,
            "last_contact": last_contact,
        })

    return {
        "items": items,
        "total": total,
        "total_all": await _count(db, select(func.count()).select_from(Student).where(Student.is_archived == False)),  # noqa: E712
        "page": page,
        "size": size,
        "pages": math.ceil(total / size) if total > 0 else 0,
    }


@router.post("")
async def create_student(
    body: StudentCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    # Скоупа здесь нет и быть не может: студента ещё не существует.
    require_access(current_user, "students", Action.create)
    phone = body.phone.strip()
    existing = await db.execute(select(Student).where(Student.phone == phone))
    existing_student = existing.scalar_one_or_none()
    if existing_student:
        raise HTTPException(
            status_code=409,
            detail="Студент с таким номером уже существует",
            headers={"X-Existing-Id": str(existing_student.id)},
        )

    student = Student(
        full_name=body.full_name.strip(),
        phone=phone,
        city=body.city,
        age=body.age,
        degree_level=body.degree_level,
        specialty=body.specialty,
        group_direction=body.group_direction,
        additional_sphere=body.additional_sphere,
        gpa=body.gpa,
        achievements_text=body.achievements_text,
        budget_per_year=body.budget_per_year,
        transcript_resume_url=body.transcript_resume_url,
        intake_year=body.intake_year,
        intake_season=body.intake_season,
    )
    db.add(student)
    await db.flush()

    await ensure_default_services(db, student.id)

    # Create explicit placeholders so the case cannot look team-ready before
    # the mandatory roles have actually been assigned.
    for role in (MentorRole(value) for value in REQUIRED_ROLES):
        db.add(MentorAssignment(
            student_id=student.id,
            mentor_id=None,
            role=role,
            assignment_status="required",
            is_active=True,
        ))
        db.add(StudentTask(
            student_id=student.id,
            task_text=f"Назначить специалиста: {role.value}",
            expected_result=f"Активное назначение роли {role.value}",
            priority="high",
            created_by=current_user.id,
            status=TaskStatus.open,
        ))

    await log_change(
        db, "student", student.id, "created", None, student.full_name,
        str(current_user.id), "manual"
    )

    admins_result = await db.execute(
        select(User).where(
            User.role.in_([UserRole.admin, UserRole.mzk_manager]),
            User.id != current_user.id,
        )
    )
    for admin in admins_result.scalars():
        db.add(Notification(
            user_id=admin.id,
            kind="student_created",
            title="Новый студент добавлен",
            body=f"{current_user.name} добавил(а) студента {student.full_name}",
            link=f"/students/{student.id}",
            priority="normal",
        ))

    await db.commit()

    # Перечитываем с eager-load: _student_to_dict обходит relationships
    # (в т.ч. только что созданные услуги), а lazy-load в async падает.
    result = await db.execute(
        select(Student)
        .options(*student_card_loaders())
        .where(Student.id == student.id)
    )
    return _student_to_dict(result.scalar_one())


def _agreement_signature_timeline_items(rows) -> list[dict]:
    """Строки (AgreementSignature, agreement_title) -> события таймлайна.

    Чистая функция ради юнит-теста без БД — тот же приём, что в
    task_sla.py/task_urgency.py: форматирование отдельно от похода за данными.
    """
    return [
        _timeline_item(
            item_id=f"agreement-signature:{signature.id}",
            at=signature.signed_at,
            kind="Регламент",
            title=title,
            text=f"Подписан, версия {signature.agreement_version}",
            href="/agreements",
            source="agreement",
            meta={"agreement_id": str(signature.agreement_id), "signature_id": str(signature.id)},
        )
        for signature, title in rows
    ]


@router.get("/{student_id}/timeline")
async def get_student_timeline(
    student_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Unified staff timeline for CRM card and workspace.

    This intentionally aggregates read-only operational events without changing
    source tables. Pagination is applied after cross-source sorting.
    """
    student_result = await db.execute(
        select(Student.id, Student.user_id).where(
            Student.id == student_id,
            Student.is_archived == False,  # noqa: E712
        )
    )
    student_row = student_result.one_or_none()
    if student_row is None:
        raise HTTPException(status_code=404, detail="Студент не найден")
    student_portal_user_id = student_row.user_id

    if current_user.role not in (UserRole.admin, UserRole.mzk_manager, UserRole.academic_head):
        mentor_student_ids = await _get_mentor_student_ids(db, current_user.id)
        if not _can_see_student(current_user, student_id, mentor_student_ids):
            raise HTTPException(status_code=404, detail="Студент не найден")

    fetch_limit = min(max(limit + offset, limit), 500)
    events: list[dict] = []

    documents = (
        await db.execute(
            select(Document)
            .where(Document.student_id == student_id)
            .order_by(Document.uploaded_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"document:{doc.id}",
            at=doc.uploaded_at,
            kind="Документ",
            title=doc.file_name,
            text=f"{doc.doc_type.value} · {'проверен' if doc.is_verified else 'на проверке'}",
            href="#documents",
            source=doc.source.value if doc.source else None,
            meta={"document_id": str(doc.id), "visible_to_student": doc.visible_to_student},
        )
        for doc in documents
    )

    tasks = (
        await db.execute(
            select(StudentTask)
            .where(StudentTask.student_id == student_id)
            .order_by(StudentTask.created_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"task:{task.id}",
            at=task.done_at or task.created_at,
            kind="Задача закрыта" if task.status.value == "done" else "Задача",
            title=task.task_text,
            text="Выполнена" if task.status.value == "done" else "Открыта",
            href="#tasks",
            source="task",
            meta={"task_id": str(task.id), "status": task.status.value},
        )
        for task in tasks
    )

    meetings = (
        await db.execute(
            select(Meeting)
            .where(Meeting.student_id == student_id)
            .order_by(Meeting.starts_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"meeting:{meeting.id}",
            at=meeting.starts_at,
            kind="Встреча",
            title=meeting.title,
            text=meeting.outcome or meeting.description or meeting.status.value,
            href=f"/workspace/students/{student_id}?tab=meetings",
            source="meeting",
            meta={
                "meeting_id": str(meeting.id),
                "status": meeting.status.value,
                "meeting_type": meeting.meeting_type.value,
            },
        )
        for meeting in meetings
    )

    communication_logs = (
        await db.execute(
            select(CommunicationLog)
            .where(CommunicationLog.student_id == student_id)
            .order_by(CommunicationLog.created_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"communication:{log.id}",
            at=log.created_at,
            kind=log.source.value,
            title=log.ai_summary or log.raw_text or log.message_type.value,
            text=log.raw_text or log.ai_summary or "",
            href="#timeline",
            source=log.source.value,
            meta={"communication_log_id": str(log.id), "message_type": log.message_type.value},
        )
        for log in communication_logs
    )

    telegram_messages = (
        await db.execute(
            select(TelegramMessage)
            .join(TelegramChatSession, TelegramMessage.session_id == TelegramChatSession.id)
            .where(TelegramChatSession.student_id == student_id)
            .order_by(TelegramMessage.created_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"telegram:{message.id}",
            at=message.created_at,
            kind="Telegram",
            title=message.raw_text or message.message_type.value,
            text=message.sender_name or "",
            href=f"/telegram-inbox/{message.chat_id}",
            source="telegram",
            meta={
                "telegram_message_id": message.telegram_message_id,
                "chat_id": str(message.chat_id),
                "message_type": message.message_type.value,
            },
        )
        for message in telegram_messages
    )

    notes = (
        await db.execute(
            select(StudentNote)
            .where(StudentNote.student_id == student_id)
            .order_by(StudentNote.created_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"note:{note.id}",
            at=note.reviewed_at or note.created_at,
            kind="AI-черновик" if note.status.value == "draft" else "Конспект",
            title=note.title,
            text=note.status.value,
            href=f"/notes/{note.id}",
            source="note",
            meta={"note_id": str(note.id), "status": note.status.value},
        )
        for note in notes
    )

    insights = (
        await db.execute(
            select(PendingInsight)
            .where(PendingInsight.student_id == student_id)
            .order_by(PendingInsight.created_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"insight:{insight.id}",
            at=insight.created_at,
            kind="AI-сигнал",
            title=insight.insight_type.value,
            text=f"{insight.status.value} · {round(float(insight.confidence or 0) * 100)}%",
            href="#timeline",
            source="ai",
            meta={"insight_id": str(insight.id), "status": insight.status.value},
        )
        for insight in insights
    )

    history_entries = (
        await db.execute(
            select(StatusHistory)
            .where(
                StatusHistory.entity_type == "student",
                StatusHistory.entity_id == student_id,
            )
            .order_by(StatusHistory.changed_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"history:{entry.id}",
            at=entry.changed_at,
            kind="Изменение CRM",
            title=entry.field_changed,
            text=f"{entry.old_value or '—'} → {entry.new_value or '—'}"
            + (f" · {entry.source}" if entry.source else ""),
            href="#history",
            source=entry.source,
            meta={"history_id": str(entry.id), "changed_by": entry.changed_by},
        )
        for entry in history_entries
    )

    from app.models.complaint import Complaint
    from app.models.confidential_note import note_visible_to_role

    complaints = (
        await db.execute(
            select(Complaint)
            .where(Complaint.student_id == student_id)
            .order_by(Complaint.created_at.desc())
            .limit(fetch_limit)
        )
    ).scalars().all()
    events.extend(
        _timeline_item(
            item_id=f"complaint:{c.id}",
            at=c.created_at,
            kind="Жалоба" if c.kind.value == "complaint" else "Рекомендация",
            title=c.subject,
            text=c.status.value,
            href="/workspace/complaints",
            source="complaint",
            meta={"complaint_id": str(c.id), "status": c.status.value, "is_sla_breached": c.is_sla_breached},
        )
        for c in complaints
        if note_visible_to_role(c.visible_to_role, current_user.role) or c.author_user_id == current_user.id
    )

    # Регламент подписывает пользователь, а не студент напрямую (у ментора,
    # МЗК и админа тоже есть свои регламенты — их подписи к студенту не
    # относятся вовсе). В таймлайн попадают только подписи самого студента —
    # через его портальный аккаунт, если он вообще есть.
    if student_portal_user_id is not None:
        from app.models.agreement import Agreement, AgreementSignature

        signatures = (
            await db.execute(
                select(AgreementSignature, Agreement.title)
                .join(Agreement, Agreement.id == AgreementSignature.agreement_id)
                .where(AgreementSignature.user_id == student_portal_user_id)
                .order_by(AgreementSignature.signed_at.desc())
                .limit(fetch_limit)
            )
        ).all()
        events.extend(_agreement_signature_timeline_items(signatures))

    events = [event for event in events if event["at"]]
    events.sort(key=lambda event: event["at"], reverse=True)
    return {"items": events[offset:offset + limit], "total": len(events), "limit": limit, "offset": offset}


def _compute_student_alerts(contracts: list[Contract], today: date, due_override: "dict | None" = None,
                            offer_received: bool = False) -> list[dict]:
    """Активные финансовые предупреждения по студенту для баннера в профиле.
    Считаем по последнему договору из фактических платежей (contract_finance):
    - оплата клиента близко/просрочена (по client_remaining_date + остаток > 0);
    - ментору осталось выплатить (mentor_total_owed − выплачено).
    Уведомления в колокольчик шлёт payment_notifier — здесь только inline-баннер."""
    if not contracts:
        return []
    contract = max(contracts, key=lambda c: c.created_at)

    def _paid(ptype) -> "Decimal | None":
        vals = [p.amount for p in contract.payments
                if p.type == ptype and p.status == PaymentStatus.paid and p.amount is not None]
        return sum(vals) if vals else None

    alerts: list[dict] = []
    look_ahead = settings.PAYMENT_DUE_LOOK_AHEAD_DAYS
    currency = contract.currency or "KZT"

    remaining = contract_finance.client_remaining(
        contract.amount, _paid(PaymentType.client_payment),
        manual_remaining=contract.client_remaining_amount,
    )
    # Режим «только просмотр» (15.11): срок — после оффера, а не «Остаток клиента
    # (дата)» из Notion (там одна дата на всех). Без оффера — «оплата после оффера».
    due = due_override[contract.id] if due_override is not None and contract.id in due_override else contract.client_remaining_date
    if due_override is not None and remaining is not None and remaining > 0 and due is None and offer_received:
        alerts.append({"level": "info", "kind": "payment_offer_received", "title": "Оффер получен, остаток к оплате",
                       "amount": float(remaining), "currency": currency, "due_date": None, "days": None})
    elif due_override is not None and remaining is not None and remaining > 0 and due is None:
        alerts.append({"level": "info", "kind": "payment_after_offer", "title": "Остаток оплатят после оффера",
                       "amount": float(remaining), "currency": currency, "due_date": None, "days": None})
    if remaining is not None and remaining > 0 and due is not None:
        days = (due - today).days
        if days < 0:
            alerts.append({
                "level": "danger", "kind": "payment_overdue",
                "title": f"Просрочена оплата клиента на {-days} дн.",
                "amount": float(remaining), "currency": currency,
                "due_date": due.isoformat(), "days": days,
            })
        elif days <= look_ahead:
            alerts.append({
                "level": "warning" if days > 3 else "danger", "kind": "payment_due",
                "title": f"Оплата клиента через {days} дн.",
                "amount": float(remaining), "currency": currency,
                "due_date": due.isoformat(), "days": days,
            })

    mentor_tbp = contract_finance.mentor_tbp(contract.mentor_total_owed, _paid(PaymentType.mentor_payout))
    if mentor_tbp is not None and mentor_tbp > 0:
        alerts.append({
            "level": "info", "kind": "mentor_unpaid",
            "title": "Ментору осталось выплатить",
            "amount": float(mentor_tbp), "currency": currency,
            "due_date": None, "days": None,
        })

    # danger → warning → info, ближайший срок выше
    order = {"danger": 0, "warning": 1, "info": 2}
    alerts.sort(key=lambda a: (order.get(a["level"], 9), a["days"] if a["days"] is not None else 9999))
    return alerts


@router.get("/{student_id}")
async def get_student(
    student_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    require_access(current_user, "students", Action.view)
    query = (
        select(Student)
        .where(Student.id == student_id)
        .options(
            *student_card_loaders(),
            selectinload(Student.contracts).selectinload(Contract.payments),
            selectinload(Student.contracts).selectinload(Contract.mzk_manager),
        )
    )
    if current_user.role == UserRole.student:
        query = query.where(Student.user_id == current_user.id)
    if current_user.role not in (UserRole.admin, UserRole.mzk_manager, UserRole.academic_head):
        query = query.where(Student.is_archived == False)  # noqa: E712
    result = await db.execute(
        query
    )
    student = result.scalar_one_or_none()
    if not student:
        raise HTTPException(status_code=404, detail="Студент не найден")

    student.contracts.sort(key=lambda c: (c.created_at, str(c.id)), reverse=True)
    data = _student_to_dict(student)
    data.update((await load_work_statuses(db, [student.id]))[student.id])
    responsibles, is_mine, team_readiness = await _student_responsibles(db, student.id, current_user.id)
    data["responsibles"] = responsibles
    data["team_readiness"] = team_readiness
    data["is_mine"] = is_mine
    data["days_in_work"] = None
    if student.contracts and student.contracts[0].signed_date:
        data["days_in_work"] = (date.today() - student.contracts[0].signed_date).days

    # Product mode: role is not an access boundary; "mine" is a work filter.
    if current_user.role in (UserRole.admin, UserRole.mzk_manager, UserRole.academic_head, UserRole.mentor):
        guardian_result = await db.execute(
            select(Guardian).where(Guardian.student_id == student_id)
        )
        guardians = guardian_result.scalars().all()
        data["guardians"] = [
            {
                "id": str(g.id),
                "full_name": g.full_name,
                "iin_masked": mask_iin(_decrypt_safe(g.iin_encrypted)) if g.iin_encrypted else None,
                "phone": g.phone,
                "email": g.email,
                "relation": g.relation.value,
                "is_primary": g.is_primary,
            }
            for g in guardians
        ]

        conf_result = await db.execute(
            select(ConfidentialNote)
            .where(ConfidentialNote.student_id == student_id)
            .order_by(ConfidentialNote.created_at)
        )
        conf_notes = conf_result.scalars().all()
        data["confidential_notes"] = [
            {
                "id": str(c.id),
                "note_text": _decrypt_safe(c.note_text_encrypted),
                "visible_to_role": c.visible_to_role.value,
                "visible_to_student": c.visible_to_student,
                "created_by": str(c.created_by),
                "created_at": c.created_at.isoformat(),
            }
            for c in conf_notes
            if student_note_visible_to_role(c.visible_to_role, current_user.role)
        ]

        contract_data = []
        for c in student.contracts:
            contract_data.append({
                "id": str(c.id),
                "signed_date": c.signed_date.isoformat() if c.signed_date else None,
                "amount": str(c.amount) if c.amount else None,
                "currency": c.currency,
                "payment_plan": c.payment_plan.value if c.payment_plan else None,
                "pipeline_status": c.pipeline_status.value if c.pipeline_status else None,
                "mzk_manager_id": str(c.mzk_manager_id) if c.mzk_manager_id else None,
                "mzk_manager_name": c.mzk_manager.name if c.mzk_manager else None,
                "ielts_payment_included": c.ielts_payment_included,
                "english_sum": str(c.english_sum) if c.english_sum else None,
                "english_paid": str(c.english_paid) if c.english_paid else None,
                "client_remaining_amount": str(c.client_remaining_amount) if c.client_remaining_amount else None,
                "client_remaining_date": c.client_remaining_date.isoformat() if c.client_remaining_date else None,
                "mentor_total_owed": str(c.mentor_total_owed) if c.mentor_total_owed else None,
                "up_sum": str(c.up_sum) if c.up_sum is not None else None,
                "up_paid": str(c.up_paid) if c.up_paid is not None else None,
                "proforientation_sum": str(c.proforientation_sum) if c.proforientation_sum is not None else None,
                "ielts_exam_fee": str(c.ielts_exam_fee) if c.ielts_exam_fee is not None else None,
                "mentor_paid": str(c.mentor_paid) if c.mentor_paid is not None else None,
                "notes": c.notes,
                "created_at": c.created_at.isoformat(),
                "payments": [
                    {
                        "id": str(p.id),
                        "type": p.type.value,
                        "amount": str(p.amount),
                        "currency": p.currency,
                        "status": p.status.value,
                        "paid_at": p.paid_at.isoformat() if p.paid_at else None,
                        "mentor_id": str(p.mentor_id) if p.mentor_id else None,
                        "note": p.note,
                    }
                    for p in c.payments
                ],
            })
        data["contracts"] = contract_data
    else:
        data["contracts"] = []
        data["guardians"] = []
        data["confidential_notes"] = []

    # Финансовые предупреждения для баннера в профиле. Выплаты менторам — только для команды.
    due_override = None
    if settings.FINANCE_VIEW_ONLY and student.contracts:
        from app.services import finance_desk
        latest = max(student.contracts, key=lambda c: c.created_at)
        rows = await finance_desk.load_notion_items(db, today=date.today(), contract_id=latest.id)
        due_override = {latest.id: rows[0].item.due_date if rows else None}
        offer_received = bool(rows) and rows[0].state.value == "upcoming" and rows[0].item.due_date is None
    else:
        offer_received = False
    alerts = _compute_student_alerts(student.contracts, date.today(), due_override, offer_received=offer_received)
    if current_user.role not in (UserRole.admin, UserRole.mzk_manager, UserRole.academic_head, UserRole.mentor):
        alerts = [a for a in alerts if a["kind"] != "mentor_unpaid"]
    data["alerts"] = alerts

    return data


@router.patch("/{student_id}")
async def update_student(
    student_id: uuid.UUID,
    body: StudentUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    require_access(current_user, "students", Action.edit)
    # Роль пускает к правке карточек вообще, скоуп — к этой конкретной. Без
    # второй строки ментор правит любого студента по прямому id: до 30.08.2026
    # эта ручка не проверяла ни того, ни другого.
    await require_student_access(db, student_id, current_user)
    if "pipeline_status" in body.model_fields_set:
        require_access(current_user, "student_work_status", Action.edit)
    result = await db.execute(select(Student).where(Student.id == student_id).with_for_update())
    student = result.scalar_one_or_none()
    if not student:
        raise HTTPException(status_code=404, detail="Студент не найден")

    updates = body.model_dump(exclude_unset=True)
    scalar_fields = [
        "full_name", "phone", "city", "age", "specialty", "group_direction",
        "additional_sphere", "gpa", "achievements_text", "budget_per_year",
        "transcript_resume_url", "intake_year", "degree_level", "intake_season",
        "work_folder_url", "work_phone",
    ]
    notion_old_values = {}
    for field in scalar_fields:
        if field in updates:
            old_val = getattr(student, field)
            new_val = updates[field]
            if old_val != new_val:
                notion_old_values[field] = old_val
                await log_change(db, "student", student.id, field, str(old_val), str(new_val), str(current_user.id))
            setattr(student, field, new_val)

    old_status = None
    if "pipeline_status" in updates:
        contract = (await db.execute(
            select(Contract).where(Contract.student_id == student_id)
            .order_by(Contract.created_at.desc(), Contract.id.desc()).limit(1)
        )).scalar_one_or_none()
        if contract is None:
            notion_old_values["pipeline_status"] = None
            contract = Contract(student_id=student_id, pipeline_status=updates["pipeline_status"])
            db.add(contract)
            await db.flush()
            await log_change(db, "contract", contract.id, "pipeline_status", None, contract.pipeline_status.value, str(current_user.id))
        else:
            old_status = contract.pipeline_status.value if contract.pipeline_status else None
            new_status = updates["pipeline_status"]
            if old_status != new_status.value:
                notion_old_values["pipeline_status"] = old_status
                await log_change(db, "contract", contract.id, "pipeline_status", old_status, new_status.value, str(current_user.id))
                contract.pipeline_status = new_status

    if "pipeline_status" in updates:
        # Persist explicit status intent even while the worker is disabled.
        # Otherwise a successful save immediately renders the old mirror value.
        notion_old_values.setdefault("pipeline_status", old_status)
        links = (await db.execute(select(NotionSnapshot).where(
            NotionSnapshot.student_id == student_id,
            NotionSnapshot.status == "linked").with_for_update())).scalars().all()
        if len(links) == 1:
            baseline = dict(links[0].synced_baseline or {})
            baseline["_portal_status"] = updates["pipeline_status"].value
            links[0].synced_baseline = baseline
    student.updated_at = datetime.now(timezone.utc)
    from app.services.notion_sync import enqueue_crm_field_edits
    notion_sync_state = await enqueue_crm_field_edits(db, student, notion_old_values)
    await db.commit()

    # _student_to_dict обходит relationships — перечитываем с eager-load,
    # иначе async lazy-load падает с MissingGreenlet
    result = await db.execute(
        select(Student)
        .options(*student_card_loaders())
        .where(Student.id == student_id)
    )
    response = _student_to_dict(result.scalar_one())
    response.update((await load_work_statuses(db, [student_id]))[student_id])
    response["notion_sync"] = notion_sync_state
    return response


@router.delete("/{student_id}")
async def archive_student(
    student_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    require_access(current_user, "students", Action.manage)
    result = await db.execute(select(Student).where(Student.id == student_id))
    student = result.scalar_one_or_none()
    if not student:
        raise HTTPException(status_code=404, detail="Студент не найден")
    student.is_archived = True
    await log_change(db, "student", student.id, "is_archived", "false", "true", str(current_user.id))
    await db.commit()
    return {"message": "Студент архивирован"}


@router.delete("/{student_id}/permanent")
async def delete_student_permanently(
    student_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    """Удалить карточку насовсем — для мусора из импортов. Необратимо.

    Архивация (`DELETE /{id}`) остаётся для настоящих студентов, которых
    нужно убрать с глаз; эта ручка — для тех, кого в базе быть не должно.
    """
    require_access(current_user, "students", Action.delete)
    student = await db.get(Student, student_id)
    if not student:
        raise HTTPException(status_code=404, detail="Студент не найден")

    # Запись в журнал — до удаления и в той же транзакции: после удаления
    # от карточки не останется ничего, кроме этой строки.
    await log_change(db, "student", student.id, "deleted", student.full_name, None, str(current_user.id))
    storage_paths = await document_storage_paths(db, student.id)
    await purge_student(db, student)
    await db.commit()
    await delete_stored_files(storage_paths)
    return {"message": "Студент удалён"}


def student_card_loaders() -> tuple:
    """Связи, которые обязан иметь загруженным объект перед `_student_to_dict`.

    Живёт рядом с сериализатором намеренно: eager-load — часть его контракта, а
    не деталь вызывающего кода. Ленивая подгрузка в async-сессии невозможна и
    падает с MissingGreenlet, то есть 500-й, а не просто лишним запросом.

    Раньше этот список дублировался в каждом вызывающем месте, и в
    `export/students/{id}` он разъехался: там грузились только applications,
    services и contracts, а сериализатор доходил до portfolio_progress и ронял
    выгрузку карточки студента. Один источник правды не даёт списку разойтись
    снова.
    """
    return (
        selectinload(Student.applications),
        selectinload(Student.contracts),
        selectinload(Student.services),
        selectinload(Student.portfolio_progress),
        selectinload(Student.documents),
        selectinload(Student.student_tasks),
        selectinload(Student.mentor_assignments),
        selectinload(Student.communication_logs),
        selectinload(Student.pending_insights),
        selectinload(Student.notes),
    )


def _student_to_dict(s: Student) -> dict:
    latest_contract = max(s.contracts, key=lambda c: (c.created_at, str(c.id)), default=None)
    return {
        "pipeline_status": latest_contract.pipeline_status.value if latest_contract and latest_contract.pipeline_status else None,
        "id": str(s.id),
        "full_name": s.full_name,
        "phone": s.phone,
        "city": s.city,
        "age": s.age,
        "degree_level": s.degree_level.value,
        "specialty": s.specialty,
        "group_direction": s.group_direction,
        "additional_sphere": s.additional_sphere,
        "gpa": s.gpa,
        "achievements_text": s.achievements_text,
        "budget_per_year": s.budget_per_year,
        "transcript_resume_url": s.transcript_resume_url,
        "intake_year": s.intake_year,
        "intake_season": s.intake_season.value if s.intake_season else None,
        "work_folder_url": s.work_folder_url,
        "work_phone": s.work_phone,
        "is_archived": s.is_archived,
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat(),
        "applications": [
            {
                "id": str(a.id),
                "country": a.country,
                "university": a.university,
                "university_id": str(a.university_id) if a.university_id else None,
                # Разворачиваем вуз здесь же: карточка студента в CRM и
                # воркспейсе читает заявки только отсюда, отдельного запроса
                # ради ссылки на вуз делать не нужно.
                "university_ref": {
                    "id": str(a.university_ref.id),
                    "name": a.university_ref.name,
                    "country_name": a.university_ref.country_name,
                    "city": a.university_ref.city,
                    "photo_url": a.university_ref.photo_url,
                    "country_flag_emoji": getattr(a.university_ref, "country_flag_emoji", None),
                    "deadline_note": a.university_ref.deadline_note,
                } if a.university_ref else None,
                "program": a.program,
                "deadline": a.deadline.isoformat() if a.deadline else None,
                "submissions_planned": a.submissions_planned,
                "submissions_done": a.submissions_done,
                "submission_status": a.submission_status.value,
                "visa_status": a.visa_status.value if a.visa_status else None,
                "scholarship_target": a.scholarship_target,
                "is_primary": a.is_primary,
                "lead_mentor_id": str(a.lead_mentor_id) if a.lead_mentor_id else None,
            }
            for a in (s.applications if s.applications else [])
        ],
        "services": [
            {
                "id": str(svc.id),
                "service_type": svc.service_type.value,
                "included": svc.included,
                "status": svc.status.value,
                "result": svc.result,
                "assigned_mentor_id": str(svc.assigned_mentor_id) if svc.assigned_mentor_id else None,
                "assigned_staff_id": str(svc.assigned_mentor_id) if svc.assigned_mentor_id else None,
                "deadline": svc.deadline.isoformat() if svc.deadline else None,
                "notes": svc.notes,
                "portfolio_directions_count": svc.portfolio_directions_count,
                "portfolio_directions_types": svc.portfolio_directions_types,
                "proforientation_specialty": svc.proforientation_specialty,
            }
            for svc in (s.services if s.services else [])
        ],
        "portfolio_progress": {
            "id": str(s.portfolio_progress.id),
            "vpp_group": s.portfolio_progress.vpp_group,
            "first_call_milestone": s.portfolio_progress.first_call_milestone,
            "deadline_text": s.portfolio_progress.deadline_text,
            "focus_areas": s.portfolio_progress.focus_areas or [],
            "status": s.portfolio_progress.status.value,
            "achievements_count": s.portfolio_progress.achievements_count,
            "calls_count": s.portfolio_progress.calls_count,
            "special_notes": s.portfolio_progress.special_notes,
        } if s.portfolio_progress else None,
        "documents": [
            {
                "id": str(d.id),
                "doc_type": d.doc_type.value,
                "file_name": d.file_name,
                "display_name": d.display_name,
                "uploaded_by": str(d.uploaded_by),
                "file_size": d.file_size,
                "mime_type": d.mime_type,
                "source": d.source.value,
                "ai_description": d.ai_description,
                "is_verified": d.is_verified,
                "visible_to_student": d.visible_to_student,
                "signature_status": d.signature_status,
                "signature_requested_at": d.signature_requested_at.isoformat() if d.signature_requested_at else None,
                "signature_viewed_at": d.signature_viewed_at.isoformat() if d.signature_viewed_at else None,
                "signature_signed_at": d.signature_signed_at.isoformat() if d.signature_signed_at else None,
                "signature_full_name": d.signature_full_name,
                "uploaded_at": d.uploaded_at.isoformat(),
            }
            for d in (s.documents if s.documents else [])
        ],
        "student_tasks": [
            {
                "id": str(t.id),
                "task_text": t.task_text,
                "status": t.status.value,
                "created_by": str(t.created_by),
                "created_at": t.created_at.isoformat(),
                "done_at": t.done_at.isoformat() if t.done_at else None,
            }
            for t in (s.student_tasks if s.student_tasks else [])
        ],
        "mentor_assignments": [
            {
                "id": str(ma.id),
                # Плейсхолдеры ролей заводятся с mentor_id=NULL (см. create_student),
                # поэтому без guard сюда уезжала строка "None" — фронт принимал её
                # за настоящий id и считал роль назначенной.
                "mentor_id": str(ma.mentor_id) if ma.mentor_id else None,
                "role": ma.role.value,
                "country_scope": ma.country_scope,
                "is_active": ma.is_active,
            }
            for ma in (s.mentor_assignments if s.mentor_assignments else [])
        ],
        "communication_logs": [
            {
                "id": str(cl.id),
                "source": cl.source.value,
                "message_type": cl.message_type.value,
                "raw_text": cl.raw_text,
                "ai_summary": cl.ai_summary,
                "zoom_call_date": cl.zoom_call_date.isoformat() if cl.zoom_call_date else None,
                "created_at": cl.created_at.isoformat(),
            }
            for cl in (s.communication_logs if s.communication_logs else [])
        ],
        "pending_insights": [
            {
                "id": str(pi.id),
                "insight_type": pi.insight_type.value,
                "proposed_changes": pi.proposed_changes,
                "confidence": float(pi.confidence),
                "risk_level": pi.risk_level.value,
                "status": pi.status.value,
                "created_at": pi.created_at.isoformat(),
            }
            for pi in (s.pending_insights if s.pending_insights else [])
            if pi.status != InsightStatus.pending or needs_review(s, pi)
        ],
        "notes": [
            {
                "id": str(n.id),
                "student_id": str(n.student_id) if n.student_id else None,
                "student_name": s.full_name,
                "title": n.title,
                "source_text": n.source_text,
                "summary_markdown": n.summary_markdown,
                "profile_snapshot": n.profile_snapshot or {},
                "suggested_changes": n.suggested_changes or {},
                "applied_changes": n.applied_changes or {},
                "status": n.status.value,
                "created_by": str(n.created_by) if n.created_by else None,
                "reviewed_by": str(n.reviewed_by) if n.reviewed_by else None,
                "created_at": n.created_at.isoformat(),
                "reviewed_at": n.reviewed_at.isoformat() if n.reviewed_at else None,
            }
            for n in sorted((s.notes if s.notes else []), key=lambda item: item.created_at, reverse=True)
        ],
    }


def _decrypt_safe(ciphertext: str | None) -> str | None:
    if not ciphertext:
        return None
    try:
        return decrypt(ciphertext)
    except Exception:
        return "[decrypt error]"
