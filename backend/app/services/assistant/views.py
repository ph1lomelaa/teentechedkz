"""Схема `assistant`: views для run_sql под ролью tte_assistant_ro.

Решение (план 30.11.2026): фильтр видимости — в теле каждого view, RLS на
базовых таблицах не используется. Views принадлежат владельцу схемы и читают
базовые таблицы с его правами, а у роли tte_assistant_ro нет ни одного права
на `public` — только SELECT на эти views. Весь периметр описан здесь и
проверяется тестом полноты (tests/test_assistant_views.py).

Контекст пользователя: бэкенд пишет строку в assistant_internal.sessions
(токен, роль, права из реестра, список доступных учеников) и делает
`SET LOCAL assistant.session = '<token>'`. Функции assistant.* читают сессию
по токену (SECURITY DEFINER), без валидной сессии фильтры дают 0 строк.

Функции вызываются через `(SELECT …)`: так Postgres считает их один раз за
запрос (InitPlan), а не на каждую строку, и для админа не строится огромный IN.

Изменили view — новая миграция вызывает `refresh_statements()` ещё раз
(схема assistant пересоздаётся целиком, данных в ней нет).
"""
from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------- фильтры
FULL = "(SELECT assistant.full_access())"
ME = "(SELECT assistant.cur_user())"
ROLE = "(SELECT assistant.cur_role())"
TG_TEXT = "(SELECT assistant.telegram_content())"


def S(col: str) -> str:
    """Ученик в скоупе пользователя (или полный доступ)."""
    return f"({FULL} OR {col} = ANY((SELECT assistant.scope_ids())::uuid[]))"


def PERM(key: str) -> str:
    return f"(SELECT assistant.has_perm('{key}'))"


def ROLES(*roles: str) -> str:
    return f"({ROLE} IN ({', '.join(repr(r) for r in roles)}))"


FIN = PERM("finance_desk:view")

# Видимость конфиденциальных записей — тот же предикат, что
# confidential_note.note_visible_to_role (admin всё; admin_only — только admin;
# МЗК и академ-хед — остальное; ментор — all_mentors).
def NOTE_VISIBLE(col: str) -> str:
    return (
        f"({ROLE} = 'admin' OR ({col}::text <> 'admin_only' AND "
        f"({ROLE} IN ('mzk_manager', 'academic_head') OR ({ROLE} = 'mentor' AND {col}::text = 'all_mentors'))))"
    )


@dataclass(frozen=True)
class ViewDef:
    name: str
    # Ключ из VISIBILITY_RULES — по нему тест полноты проверяет тело view.
    rule: str
    # Таблицы public, которые этот view покрывает.
    tables: tuple[str, ...]
    description: str
    sql: str


# Правила видимости: ключ → (кто видит, обязательный фрагмент в теле view).
VISIBILITY_RULES: dict[str, tuple[str, str]] = {
    "student_scope": ("персонал по скоупу учеников", "assistant.scope_ids()"),
    "finance": ("роли с finance_desk:view, по скоупу", "assistant.has_perm('finance_desk:view')"),
    "telegram": ("персонал по скоупу; текст — при флаге", "assistant.telegram_content()"),
    "roles": ("перечисленные роли", "assistant.cur_role()"),
    "self_or_roles": ("перечисленные роли или сам сотрудник", "assistant.cur_user()"),
    "reference": ("весь персонал с assistant:view (справочник)", ""),
}


VIEWS: tuple[ViewDef, ...] = (
    # ---------------------------------------------------------------- ученики
    ViewDef("students", "student_scope", ("students",),
            "Ученики. Контакты (телефоны, Telegram) не включены.",
            f"""SELECT s.id, s.full_name, s.city, s.age, s.degree_level::text AS degree_level,
       s.specialty, s.group_direction, s.additional_sphere, s.gpa, s.budget_per_year,
       s.intake_year, s.intake_season::text AS intake_season, s.is_archived,
       (s.user_id IS NOT NULL) AS has_portal, (s.telegram_linked_at IS NOT NULL) AS telegram_linked,
       s.created_at, s.updated_at
FROM public.students s
WHERE {S('s.id')}"""),

    ViewDef("contracts", "student_scope", ("contracts",),
            "Договоры: статус воронки и МЗК. Суммы — во view contract_finance.",
            f"""SELECT c.id, c.student_id, c.number, c.signed_date, c.contract_type,
       c.pipeline_status::text AS pipeline_status, c.payment_plan::text AS payment_plan,
       c.mzk_manager_id, c.ielts_payment_included, c.documents_checked_at, c.created_at
FROM public.contracts c
WHERE {S('c.student_id')}"""),

    ViewDef("contract_finance", "finance", (),
            "Суммы по договорам: стоимость, остаток клиента, английский, UP, профориентация, выплаты ментору.",
            f"""SELECT c.id AS contract_id, c.student_id, c.amount, c.currency, c.client_remaining_amount,
       c.client_remaining_date, c.remaining_date_set_at, c.english_sum, c.english_paid,
       c.up_sum, c.up_paid, c.proforientation_sum, c.ielts_exam_fee,
       c.mentor_total_owed, c.mentor_paid
FROM public.contracts c
WHERE {FIN} AND {S('c.student_id')}"""),

    ViewDef("contract_addenda", "student_scope", ("contract_addenda",),
            "Допсоглашения: переносы и паузы.",
            f"""SELECT a.id, a.contract_id, a.student_id, a.number, a.reason, a.current_intake, a.new_intake,
       a.country_name, a.transfer_start, a.transfer_end, a.resume_date, a.contract_expires_at,
       a.status::text AS status, a.created_at, a.updated_at
FROM public.contract_addenda a
WHERE {S('a.student_id')}"""),

    ViewDef("services", "student_scope", ("services",),
            "Купленные услуги ученика (профориентация, IELTS, SAT, портфолио, английский).",
            f"""SELECT sv.id, sv.student_id, sv.contract_id, sv.service_type::text AS service_type, sv.included,
       sv.status::text AS status, sv.result, sv.assigned_mentor_id, sv.deadline, sv.notes,
       sv.created_at, sv.updated_at
FROM public.services sv
WHERE {S('sv.student_id')}"""),

    ViewDef("mentor_assignments", "student_scope", ("mentor_assignments",),
            "Команда ученика: кто какой ментор (lead, ielts, sat, portfolio, visa, mzk…).",
            f"""SELECT ma.id, ma.student_id, ma.mentor_id, ma.role::text AS role, ma.country_scope,
       ma.functional_zone, ma.assignment_status, ma.is_active, ma.assigned_at, ma.first_task_due_date
FROM public.mentor_assignments ma
WHERE {S('ma.student_id')}"""),

    ViewDef("mentor_assignment_history", "student_scope", ("mentor_assignment_history",),
            "Смены ментора с причиной.",
            f"""SELECT h.id, h.student_id, h.role, h.previous_mentor_id, h.replacement_mentor_id, h.reason,
       h.changed_by, h.created_at
FROM public.mentor_assignment_history h
WHERE {S('h.student_id')}"""),

    ViewDef("student_responsibilities", "student_scope", ("student_responsibilities",),
            "Кто отвечает за область работы с учеником (встречи, Telegram, задачи…).",
            f"""SELECT r.id, r.student_id, r.area::text AS area, r.user_id, r.assigned_at, r.note
FROM public.student_responsibilities r
WHERE {S('r.student_id')}"""),

    ViewDef("applications", "student_scope", ("applications",),
            "Подачи в вузы: страна, вуз, дедлайн, статус подачи и визы.",
            f"""SELECT ap.id, ap.student_id, ap.contract_id, ap.country, ap.university, ap.university_id,
       ap.program, ap.deadline, ap.submissions_planned, ap.submissions_done,
       ap.submission_status::text AS submission_status, ap.visa_status::text AS visa_status,
       ap.scholarship_target, ap.is_primary, ap.lead_mentor_id
FROM public.applications ap
WHERE {S('ap.student_id')}"""),

    ViewDef("student_universities", "student_scope", ("student_universities",),
            "Список вузов ученика с заметкой и приоритетом.",
            f"""SELECT su.id, su.student_id, su.university_id, su.added_by_role, su.note, su.priority,
       su.created_at, su.updated_at
FROM public.student_universities su
WHERE {S('su.student_id')}"""),

    ViewDef("documents", "student_scope", ("documents",),
            "Документы ученика (метаданные, без файлов). Текст — инструментом read_attachment.",
            f"""SELECT d.id, d.student_id, d.service_id, d.doc_type::text AS doc_type,
       COALESCE(d.display_name, d.file_name) AS name, d.mime_type, d.file_size,
       d.source::text AS source, d.ai_description, d.is_verified, d.visible_to_student,
       d.signature_status, d.signature_signed_at, d.uploaded_by, d.uploaded_at
FROM public.documents d
WHERE d.doc_type::text <> 'id_scan' AND {S('d.student_id')}"""),

    ViewDef("portfolio_progress", "student_scope", ("portfolio_progress", "portfolio_focus"),
            "Прогресс портфолио ученика и фокус.",
            f"""SELECT pp.id, pp.student_id, pp.vpp_group, pp.status::text AS status, pp.achievements_count,
       pp.calls_count, pp.focus_areas, pp.special_notes, pp.updated_at, pf.text AS focus_text
FROM public.portfolio_progress pp
LEFT JOIN public.portfolio_focus pf ON pf.student_id = pp.student_id
WHERE {S('pp.student_id')}"""),

    ViewDef("student_activities", "student_scope", ("student_activities",),
            "Активности портфолио ученика: статус, цель, результат, проверка.",
            f"""SELECT sa.id, sa.student_id, sa.intake_id, a.title AS activity_title, a.direction, a.kind,
       sa.mentor_id, sa.decision, sa.status, sa.goal, sa.personal_deadline, sa.result_text,
       sa.result_review_status, sa.result_submitted_at, sa.result_reviewed_at, sa.is_historical,
       sa.created_at
FROM public.student_activities sa
JOIN public.activity_intakes ai ON ai.id = sa.intake_id
JOIN public.activities a ON a.id = ai.activity_id
WHERE {S('sa.student_id')}"""),

    ViewDef("pending_insights", "student_scope", ("pending_insights",),
            "Предложения ИИ по изменению карточки ученика, ждущие проверки.",
            f"""SELECT pi.id, pi.student_id, pi.insight_type::text AS insight_type, pi.proposed_changes,
       pi.confidence, pi.risk_level::text AS risk_level, pi.status::text AS status, pi.created_at,
       pi.reviewed_at
FROM public.pending_insights pi
WHERE {S('pi.student_id')}"""),

    ViewDef("communication_log", "student_scope", ("communication_log",),
            "Журнал коммуникаций: звонки, события с кратким ИИ-резюме.",
            f"""SELECT cl.id, cl.student_id, cl.source::text AS source, cl.message_type::text AS message_type,
       cl.ai_summary, cl.zoom_call_date, cl.zoom_duration_min, cl.created_at
FROM public.communication_log cl
WHERE {S('cl.student_id')}"""),

    # ---------------------------------------------------------------- роадмапы и задачи
    ViewDef("roadmaps", "student_scope", ("roadmaps",),
            "Роадмап ученика (страна, степень, год, статус).",
            f"""SELECT r.id, r.student_id, r.mentor_id, r.template_id, r.name, r.country_name, r.degree, r.year,
       r.status::text AS status, r.created_at
FROM public.roadmaps r
WHERE {S('r.student_id')}"""),

    ViewDef("stages", "student_scope", ("stages",),
            "Этапы роадмапа.",
            f"""SELECT st.id, st.roadmap_id, r.student_id, st.name, st.position, st.status::text AS status,
       st.visible_to_student
FROM public.stages st
JOIN public.roadmaps r ON r.id = st.roadmap_id
WHERE {S('r.student_id')}"""),

    ViewDef("roadmap_tasks", "student_scope", ("roadmap_tasks", "roadmap_subtasks", "roadmap_task_submissions"),
            "Задачи роадмапа: статус, проверка, срок, исполнитель.",
            f"""SELECT t.id, t.student_id, t.roadmap_id, t.stage_id, t.title, t.description, t.expected_result,
       t.priority::text AS priority, t.audience::text AS audience, t.status::text AS status,
       t.review_status::text AS review_status, t.requires_review, t.assignee_id, t.due_date,
       t.completed_at, t.reviewed_at, t.review_comment, t.visible_to_student, t.created_at, t.updated_at,
       (SELECT count(*) FROM public.roadmap_subtasks rs WHERE rs.task_id = t.id AND rs.deleted_at IS NULL) AS subtasks_total,
       (SELECT count(*) FROM public.roadmap_subtasks rs WHERE rs.task_id = t.id AND rs.deleted_at IS NULL AND rs.is_done) AS subtasks_done
FROM public.roadmap_tasks t
WHERE t.deleted_at IS NULL AND {S('t.student_id')}"""),

    ViewDef("student_tasks", "student_scope", ("student_tasks", "task_evidence"),
            "Задачи ученику/ментору: статус, сроки SLA, результат. Задачи без ученика видят руководители и сам исполнитель/автор.",
            f"""SELECT t.id, t.student_id, t.service_id, t.task_text, t.expected_result, t.result_text, t.priority,
       t.created_by, t.assignee_id, t.status::text AS status, t.created_at, t.due_date, t.original_due_date,
       t.done_at, t.submitted_at, t.accepted_at, t.review_note, t.sla_due_at, t.sla_penalty_color
FROM public.student_tasks t
WHERE (t.student_id IS NOT NULL AND {S('t.student_id')})
   OR (t.student_id IS NULL AND ({FULL} OR t.created_by = {ME} OR t.assignee_id = {ME}))"""),

    # ---------------------------------------------------------------- встречи и конспекты
    ViewDef("meetings", "student_scope", ("meetings",),
            "Встречи (созвоны) с учеником: тип, время, статус, итог.",
            f"""SELECT m.id, m.student_id, m.service_id, m.mentor_id, m.title, m.meeting_type::text AS meeting_type,
       m.description, m.outcome, m.starts_at, m.ends_at, m.status::text AS status,
       (m.recording_url <> '') AS has_recording, m.created_by, m.created_at
FROM public.meetings m
WHERE {S('m.student_id')}"""),

    ViewDef("note_sessions", "student_scope", ("note_sessions", "note_session_audio_chunks"),
            "Записи встреч (бот/загрузка). Без ученика — видят admin, академ-хед и автор.",
            f"""SELECT ns.id, ns.student_id, ns.meeting_id, ns.note_id, ns.title, ns.source, ns.language,
       ns.status::text AS status, ns.started_at, ns.ended_at, ns.created_by, ns.bot_provider, ns.bot_status,
       ns.quality, ns.updated_at
FROM public.note_sessions ns
WHERE (ns.student_id IS NOT NULL AND {S('ns.student_id')})
   OR (ns.student_id IS NULL AND ({ROLES('admin', 'academic_head')} OR ns.created_by = {ME}))"""),

    ViewDef("note_transcripts", "student_scope", ("note_transcripts",),
            "Транскрипт встречи по фрагментам (speaker, text). Для поиска лучше search_transcripts.",
            f"""SELECT nt.id, nt.session_id, ns.student_id, nt.sequence_no, nt.speaker, nt.text, nt.timestamp
FROM public.note_transcripts nt
JOIN public.note_sessions ns ON ns.id = nt.session_id
WHERE (ns.student_id IS NOT NULL AND {S('ns.student_id')})
   OR (ns.student_id IS NULL AND ({ROLES('admin', 'academic_head')} OR ns.created_by = {ME}))"""),

    ViewDef("student_notes", "student_scope", ("student_notes",),
            "Конспекты встреч: summary_markdown (для команды), student_summary_markdown (для ученика).",
            f"""SELECT n.id, n.student_id, n.service_id, n.title, n.summary_markdown, n.student_summary_markdown,
       n.status::text AS status, n.source_kind, n.is_important, n.published_to_student, n.published_at,
       n.created_by, n.reviewed_by, n.created_at, n.reviewed_at
FROM public.student_notes n
WHERE (n.student_id IS NOT NULL AND {S('n.student_id')})
   OR (n.student_id IS NULL AND ({ROLES('admin', 'academic_head')} OR n.created_by = {ME}))"""),

    # ---------------------------------------------------------------- Telegram
    ViewDef("telegram_chats", "telegram", ("telegram_chats", "telegram_chat_sessions"),
            "Telegram-чаты и привязка к ученику. Непривязанные чаты видят admin и академ-хед.",
            f"""SELECT tc.id, tc.chat_type::text AS chat_type,
       CASE WHEN {TG_TEXT} THEN tc.title END AS title,
       tc.status::text AS status, cs.id AS session_id, cs.student_id, cs.status::text AS session_status,
       cs.opened_at, cs.closed_at, tc.created_at, tc.updated_at
FROM public.telegram_chats tc
LEFT JOIN LATERAL (
    SELECT s.* FROM public.telegram_chat_sessions s WHERE s.chat_id = tc.id
    ORDER BY (s.status::text = 'active') DESC, s.opened_at DESC LIMIT 1
) cs ON true
WHERE (cs.student_id IS NOT NULL AND {S('cs.student_id')})
   OR (cs.student_id IS NULL AND {ROLES('admin', 'academic_head')})"""),

    ViewDef("telegram_messages", "telegram", ("telegram_messages", "telegram_attachments"),
            "Сообщения Telegram-чатов. is_staff — написал сотрудник платформы. text пуст, если тексты чатов выключены.",
            f"""SELECT tm.id, tm.chat_id, tm.session_id, cs.student_id, tm.sent_by_user_id,
       (tm.sent_by_user_id IS NOT NULL) AS is_staff, tm.sender_name, tm.message_type::text AS message_type,
       CASE WHEN {TG_TEXT} THEN tm.raw_text END AS text, tm.created_at
FROM public.telegram_messages tm
LEFT JOIN public.telegram_chat_sessions cs ON cs.id = tm.session_id
WHERE (cs.student_id IS NOT NULL AND {S('cs.student_id')})
   OR (cs.student_id IS NULL AND {ROLES('admin', 'academic_head')})"""),

    # ---------------------------------------------------------------- финансы
    ViewDef("payments", "finance", ("payments",),
            "Платежи: клиентские, выплаты менторам, английский, возвраты.",
            f"""SELECT p.id, p.contract_id, c.student_id, p.type::text AS type, p.amount, p.currency,
       p.status::text AS status, p.paid_at, p.method::text AS method, p.mentor_id, p.note,
       p.schedule_item_id, p.cancelled_at, p.reconciled_at
FROM public.payments p
JOIN public.contracts c ON c.id = p.contract_id
WHERE {FIN} AND {S('c.student_id')}"""),

    ViewDef("payment_schedule_items", "finance", ("payment_schedule_items", "payment_allocations"),
            "График платежей: что и когда клиент должен заплатить; paid_amount — сколько уже закрыто оплатами.",
            f"""SELECT ps.id, ps.contract_id, ps.student_id, ps.kind::text AS kind, ps.label, ps.amount, ps.currency,
       ps.due_date, ps.after_offer, ps.note, ps.cancelled_at, ps.created_at,
       COALESCE((SELECT sum(pa.amount) FROM public.payment_allocations pa WHERE pa.schedule_item_id = ps.id), 0) AS paid_amount
FROM public.payment_schedule_items ps
WHERE {FIN} AND {S('ps.student_id')}"""),

    ViewDef("debt_actions", "finance", ("debt_actions",),
            "Работа с долгами: звонки, обещания оплатить.",
            f"""SELECT da.id, da.schedule_item_id, da.contract_id, c.student_id, da.kind, da.channel, da.result,
       da.promise_date, da.promise_amount, da.actor_id, da.created_at
FROM public.debt_actions da
JOIN public.contracts c ON c.id = da.contract_id
WHERE {FIN} AND {S('c.student_id')}"""),

    ViewDef("refund_cases", "finance", ("refund_cases",),
            "Возвраты: статус, сумма, решение.",
            f"""SELECT rc.id, rc.contract_id, rc.student_id, rc.mzk_manager_id, rc.amount, rc.reason,
       rc.level::text AS level, rc.status::text AS status, rc.opened_at, rc.resolved_at, rc.decision,
       rc.approved_amount, rc.created_at
FROM public.refund_cases rc
WHERE {FIN} AND ({FULL} OR rc.student_id = ANY((SELECT assistant.scope_ids())::uuid[]))"""),

    ViewDef("service_acts", "finance", ("service_acts",),
            "Акты оказанных услуг (метаданные).",
            f"""SELECT sa.id, sa.student_id, sa.status, sa.file_name, sa.created_at, sa.generated_at, sa.shared_at
FROM public.service_acts sa
WHERE {FIN} AND {S('sa.student_id')}"""),

    # ---------------------------------------------------------------- команда
    ViewDef("staff", "reference", ("users",),
            "Сотрудники: имя, роль, специализации, активность. Без email, телефонов и паролей.",
            """SELECT u.id, u.name, u.role::text AS role, u.is_active, u.mentor_specialties,
       (u.telegram_id IS NOT NULL) AS telegram_linked, u.last_login_at, u.created_at
FROM public.users u
WHERE u.role::text <> 'student'"""),

    ViewDef("mentor_stage_rewards", "self_or_roles", ("mentor_stage_rewards",),
            "Вознаграждения менторов за этапы.",
            f"""SELECT r.id, r.student_id, r.mentor_id, r.stage::text AS stage, r.computed_amount,
       r.stage_pct_applied, r.accepted, r.accepted_at, r.created_at
FROM public.mentor_stage_rewards r
WHERE {ROLES('admin', 'academic_head', 'finance_manager')} OR r.mentor_id = {ME}"""),

    ViewDef("mentor_task_penalties", "self_or_roles", ("mentor_task_penalties",),
            "Штрафы менторам за просрочку задач (жёлтый/оранжевый/красный).",
            f"""SELECT p.id, p.mentor_id, p.task_id, p.color::text AS color, p.amount, p.recorded_at, p.contested
FROM public.mentor_task_penalties p
WHERE {ROLES('admin', 'academic_head', 'finance_manager')} OR p.mentor_id = {ME}"""),

    ViewDef("mzk_quality_scores", "self_or_roles", ("mzk_quality_scores", "mzk_reviews"),
            "Оценка качества МЗК по месяцам и бонус.",
            f"""SELECT q.id, q.mzk_manager_id, q.period_year, q.period_month, q.valid_reviews_count,
       q.positive_reviews_count, q.score_pct, q.bonus_amount, q.disqualified, q.approved_at, q.computed_at
FROM public.mzk_quality_scores q
WHERE {ROLES('admin', 'academic_head', 'finance_manager')} OR q.mzk_manager_id = {ME}"""),

    ViewDef("user_checkins", "self_or_roles", ("user_checkins",),
            "Ежедневные отметки сотрудников (вовремя/опоздал/пропустил).",
            f"""SELECT c.id, c.user_id, c.checkin_date, c.status::text AS status, c.checked_in_at, c.note
FROM public.user_checkins c
WHERE {ROLES('admin', 'academic_head')} OR c.user_id = {ME}"""),

    ViewDef("complaints", "roles", ("complaints", "complaint_replies"),
            "Жалобы и рекомендации: категория, статус, SLA, ответы.",
            f"""SELECT cp.id, cp.student_id, cp.kind::text AS kind, cp.applicant_type::text AS applicant_type,
       cp.category::text AS category, cp.subject, cp.body, cp.final_answer, cp.decision,
       cp.status::text AS status, cp.assigned_to, cp.created_at, cp.first_response_at, cp.resolved_at,
       cp.is_sla_breached, cp.risk_level
FROM public.complaints cp
WHERE {ROLES('admin', 'academic_head', 'mzk_manager')} AND {NOTE_VISIBLE('cp.visible_to_role')}
  AND (cp.student_id IS NULL OR {S('cp.student_id')})"""),

    ViewDef("status_history", "roles", ("status_history",),
            "История изменений полей (кто, что, когда).",
            f"""SELECT h.id, h.entity_type, h.entity_id, h.field_changed, h.old_value, h.new_value, h.changed_by,
       h.source, h.changed_at
FROM public.status_history h
WHERE {ROLES('admin')}"""),

    ViewDef("audit_log", "roles", ("audit_logs",),
            "Журнал безопасности: входы, смены прав, приглашения. Без IP и email.",
            f"""SELECT a.id, a.action::text AS action, a.actor_user_id, a.target_user_id, a.target_type, a.target_id,
       a.created_at
FROM public.audit_logs a
WHERE {ROLES('admin')}"""),

    ViewDef("notion_snapshots", "roles", ("notion_snapshots",),
            "Снимки карточек Notion (normalized_data — поля как в Notion, без телефонов).",
            f"""SELECT ns.id, ns.notion_url, ns.full_name, ns.normalized_data - ARRAY['phone', 'phone_exact', 'phone_number', 'email', 'parent_phone'] AS normalized_data,
       ns.student_id, ns.status::text AS status, ns.notion_last_edited_at, ns.synced_at
FROM public.notion_snapshots ns
WHERE {ROLES('admin', 'academic_head', 'mzk_manager')} AND (ns.student_id IS NULL OR {S('ns.student_id')})"""),

    ViewDef("intake_submissions", "roles", ("intake_submissions",),
            "Анкеты поступления из Google Forms (без сырых ответов и телефонов).",
            f"""SELECT i.id, i.source::text AS source, i.submitted_at, i.full_name, i.manager_name, i.student_id,
       i.status::text AS status, i.created_at
FROM public.intake_submissions i
WHERE {ROLES('admin', 'academic_head', 'mzk_manager')} AND (i.student_id IS NULL OR {S('i.student_id')})"""),

    ViewDef("security_incidents", "roles", ("security_incidents",),
            "Инциденты безопасности.",
            f"""SELECT si.id, si.kind::text AS kind, si.status::text AS status, si.title, si.owner_id, si.created_at,
       si.resolved_at, si.closed_at
FROM public.security_incidents si
WHERE {ROLES('admin')}"""),

    # ---------------------------------------------------------------- справочники
    ViewDef("knowledge_articles", "reference", ("knowledge_articles",),
            "Регламенты и статьи базы знаний (из Notion). Для поиска — search_knowledge.",
            """SELECT k.id, k.title, k.category, k.body_html, k.source_notion_url, k.synced_at
FROM public.knowledge_articles k"""),

    ViewDef("universities", "reference", ("universities",),
            "Справочник вузов.",
            """SELECT u.id, u.name, u.country_name, u.city, u.world_ranking, u.tuition_range, u.has_grants,
       u.has_grants_status, u.grant_note, u.deadline_note, u.website
FROM public.universities u"""),

    ViewDef("scholarships", "reference", ("scholarships",),
            "Справочник стипендий и грантов.",
            """SELECT s.id, s.name, s.country_id, s.description, s.requirements, s.deadline, s.amount
FROM public.scholarships s"""),

    ViewDef("countries", "reference", ("country_reference",),
            "Справочник стран.",
            """SELECT c.id, c.country_name, c.code, c.vpp_required, c.submission_deadline_notes, c.notes
FROM public.country_reference c"""),

    ViewDef("roadmap_templates", "reference", ("roadmap_templates", "template_stages", "template_tasks", "template_subtasks"),
            "Шаблоны роадмапов.",
            """SELECT t.id, t.name, t.country_name, t.degree, t.year, t.description, t.revision, t.created_at
FROM public.roadmap_templates t"""),

    ViewDef("activities", "reference", ("activities", "activity_intakes", "activity_step_templates"),
            "Каталог активностей портфолио (олимпиады, проекты, волонтёрство).",
            """SELECT a.id, a.title, a.direction, a.kind, a.organizer, a.country, a.description, a.eligibility,
       a.experience_type, a.created_at
FROM public.activities a
WHERE a.portfolio_student_id IS NULL"""),
)


# Таблицы, которых нет в views, и почему. Тест полноты требует, чтобы каждая
# таблица Base.metadata была либо во VIEWS[*].tables, либо здесь.
EXCLUDED_TABLES: dict[str, str] = {
    "refresh_tokens": "токены сессий",
    "oauth_clients": "служебные записи подключения Claude (MCP)",
    "oauth_codes": "одноразовые коды входа Claude (MCP)",
    "oauth_tokens": "токены подключения Claude (MCP)",
    "user_emails": "email-адреса",
    "university_credentials": "логины и пароли от порталов вузов",
    "trustme_contract_links": "ЭЦП: зашифрованный профиль клиента",
    "trustme_documents": "ЭЦП: документы подписания",
    "meeting_bot_events": "сырые webhook-payload'ы",
    "permission_overrides": "настройка прав",
    "guardians": "контакты и ИИН родителей",
    "emergency_contacts": "контакты",
    "confidential_notes": "текст зашифрован; через get_record(sections=[confidential])",
    "student_invites": "токены приглашений",
    "telegram_pairing_codes": "коды привязки",
    "telegram_invite_links": "ссылки-приглашения",
    "telegram_participant_identities": "сопоставление Telegram-аккаунтов",
    "meeting_telegram_deliveries": "служебный журнал доставки",
    "access_requests": "заявки на доступ (ПДн новых пользователей)",
    "agreements": "тексты регламентов для подписи",
    "agreement_signatures": "подписи сотрудников",
    "ai_analysis_runs": "сырые входы и выходы ИИ",
    "intake_ai_checks": "сырые входы и выходы ИИ",
    "background_jobs": "служебные задачи",
    "sync_status": "служебный статус синхронизаций",
    "notion_field_sync_outbox": "служебная очередь Notion",
    "notion_person_links": "служебное сопоставление имён Notion",
    "finance_change_events": "служебный журнал правок Notion",
    "finance_closed_months": "служебное: закрытые месяцы",
    "finance_mail_deliveries": "служебный журнал писем",
    "finance_mail_events": "служебный журнал писем",
    "act_mail_attempts": "служебный журнал писем",
    "reward_rules": "конфигурация начислений",
    "conversations": "внутренние личные переписки сотрудников",
    "conversation_members": "внутренние личные переписки сотрудников",
    "messages": "внутренние личные переписки сотрудников",
    "message_attachments": "внутренние личные переписки сотрудников",
    "workspace_message_reads": "служебные отметки прочтения",
    "notifications": "личные уведомления пользователей",
    "questionnaires": "анкеты-опросники: ответы содержат ПДн, через отдельный инструмент позже",
    "questionnaire_questions": "анкеты-опросники",
    "questionnaire_responses": "анкеты-опросники: ответы содержат ПДн",
    "questionnaire_templates": "анкеты-опросники",
    "portfolio_document_links": "служебная связь",
    "assistant_threads": "данные самого ассистента",
    "assistant_messages": "данные самого ассистента",
    "assistant_actions": "данные самого ассистента",
    "assistant_exports": "данные самого ассистента",
    "assistant_jobs": "данные самого ассистента",
    "assistant_digests": "данные самого ассистента",
    "assistant_usage": "данные самого ассистента",
    "assistant_examples": "данные самого ассистента (библиотека примеров)",
    "assistant_attachments": "файлы, приложенные к вопросам (видит только автор)",
    "assistant_memory": "поправки к ассистенту (подаются в контекст сервером)",
}

RO_ROLE = "tte_assistant_ro"


def _functions_sql() -> list[str]:
    session = (
        "(SELECT s FROM assistant_internal.sessions s "
        "WHERE s.token = NULLIF(current_setting('assistant.session', true), '')::uuid "
        "AND s.expires_at > now())"
    )
    defs = {
        "cur_user() RETURNS uuid": f"SELECT ({session}).user_id",
        "cur_role() RETURNS text": f"SELECT COALESCE(({session}).role, '')",
        "full_access() RETURNS boolean": f"SELECT COALESCE(({session}).full_access, false)",
        "scope_ids() RETURNS uuid[]": f"SELECT COALESCE(({session}).student_ids, '{{}}'::uuid[])",
        "telegram_content() RETURNS boolean": f"SELECT COALESCE(({session}).telegram_content, false)",
        "has_perm(p text) RETURNS boolean": f"SELECT COALESCE(p = ANY(({session}).perms), false)",
    }
    out = []
    for signature, body in defs.items():
        out.append(
            f"CREATE FUNCTION assistant.{signature} LANGUAGE sql STABLE SECURITY DEFINER "
            f"SET search_path = pg_catalog, assistant_internal AS $fn$ {body} $fn$"
        )
    return out


def refresh_statements() -> list[str]:
    """Пересоздать схему assistant (views + функции). Данных в схеме нет."""
    stmts = [
        "DROP SCHEMA IF EXISTS assistant CASCADE",
        "CREATE SCHEMA assistant",
        "REVOKE ALL ON SCHEMA assistant FROM PUBLIC",
        *_functions_sql(),
        "REVOKE ALL ON ALL FUNCTIONS IN SCHEMA assistant FROM PUBLIC",
    ]
    for view in VIEWS:
        stmts.append(f"CREATE VIEW assistant.{view.name} WITH (security_barrier = true) AS\n{view.sql}")
        stmts.append(f"COMMENT ON VIEW assistant.{view.name} IS {_quote(view.description)}")
    stmts.append(_grants_block())
    return stmts


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _grants_block() -> str:
    """Права роли ro — только если роль есть (миграция могла не создать её без CREATEROLE)."""
    return f"""DO $grants$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RO_ROLE}') THEN
    GRANT USAGE ON SCHEMA assistant TO {RO_ROLE};
    GRANT SELECT ON ALL TABLES IN SCHEMA assistant TO {RO_ROLE};
    GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA assistant TO {RO_ROLE};
  END IF;
END
$grants$"""


def role_statements(password: str) -> list[str]:
    """Роль tte_assistant_ro. Без CREATEROLE у пользователя миграций — только NOTICE,
    чтобы бэкенд стартовал; run_sql тогда недоступен (ASSISTANT_DATABASE_URL пуст)."""
    login = f"LOGIN PASSWORD {_quote(password)}" if password else "NOLOGIN"
    return [f"""DO $role$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RO_ROLE}') THEN
    CREATE ROLE {RO_ROLE} {login} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
  ELSE
    ALTER ROLE {RO_ROLE} {login};
  END IF;
  ALTER ROLE {RO_ROLE} SET default_transaction_read_only = on;
  ALTER ROLE {RO_ROLE} SET statement_timeout = '8s';
  ALTER ROLE {RO_ROLE} SET search_path = assistant;
  EXECUTE format('REVOKE ALL ON SCHEMA public FROM %I', '{RO_ROLE}');
EXCEPTION WHEN insufficient_privilege THEN
  RAISE NOTICE 'assistant: нет прав создать роль {RO_ROLE}, run_sql будет недоступен';
END
$role$"""]


def internal_statements() -> list[str]:
    return [
        "CREATE SCHEMA IF NOT EXISTS assistant_internal",
        "REVOKE ALL ON SCHEMA assistant_internal FROM PUBLIC",
        """CREATE TABLE IF NOT EXISTS assistant_internal.sessions (
    token uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    role text NOT NULL,
    perms text[] NOT NULL DEFAULT '{}',
    full_access boolean NOT NULL DEFAULT false,
    student_ids uuid[] NOT NULL DEFAULT '{}',
    telegram_content boolean NOT NULL DEFAULT false,
    expires_at timestamptz NOT NULL
)""",
        "REVOKE ALL ON assistant_internal.sessions FROM PUBLIC",
        "CREATE INDEX IF NOT EXISTS ix_assistant_sessions_expires ON assistant_internal.sessions (expires_at)",
    ]


# Индексы под типовые запросы ассистента (уточняются по EXPLAIN на копии прода).
INDEX_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_communication_log_student_id ON communication_log (student_id)",
    "CREATE INDEX IF NOT EXISTS ix_telegram_messages_session_created ON telegram_messages (session_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_telegram_messages_chat_created ON telegram_messages (chat_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_student_tasks_student_status ON student_tasks (student_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_payments_contract_paid ON payments (contract_id, paid_at)",
    "CREATE INDEX IF NOT EXISTS ix_telegram_messages_text_trgm ON telegram_messages USING gin (raw_text gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS ix_note_transcripts_text_trgm ON note_transcripts USING gin (text gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS ix_students_full_name_trgm ON students USING gin (full_name gin_trgm_ops)",
)
