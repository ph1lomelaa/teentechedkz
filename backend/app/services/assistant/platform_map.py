"""Справочник платформы для системного промпта ассистента.

Собирается из кода, чтобы не расходиться с ним: views и их колонки — из
views.VIEWS (разбор SELECT через sqlglot), значения перечислений — из моделей
(Base.metadata). Пояснения колонок — COLUMN_HINTS (общие имена) и
VIEW_COLUMN_HINTS (особые). Тест полноты проверяет, что у каждой колонки
каждого view есть пояснение.
"""
from __future__ import annotations

from functools import lru_cache

import sqlglot
from sqlglot import exp

from app.services.assistant.views import VIEWS, ViewDef

COLUMN_HINTS: dict[str, str] = {
    "id": "идентификатор записи",
    "student_id": "ученик (students.id)",
    "contract_id": "договор (contracts.id)",
    "mentor_id": "ментор (staff.id)",
    "user_id": "сотрудник (staff.id)",
    "created_by": "кто создал (staff.id)",
    "created_at": "когда создано",
    "updated_at": "когда изменено",
    "status": "статус",
    "title": "заголовок",
    "name": "название / имя",
    "full_name": "ФИО (в ответе — метка ученика)",
    "description": "описание",
    "note": "заметка",
    "notes": "заметки",
    "reason": "причина",
    "amount": "сумма",
    "currency": "валюта",
    "due_date": "срок",
    "deadline": "дедлайн",
    "country_name": "страна",
    "country": "страна",
    "city": "город",
    "priority": "приоритет",
    "position": "порядок",
    "role": "роль",
    "kind": "вид",
    "label": "подпись",
    "number": "номер",
    "result": "результат",
    "result_text": "результат текстом",
    "text": "текст",
    "year": "год",
    "degree": "степень",
    "source": "источник",
    "type": "тип",
    "link": "ссылка в платформе",
    "assignee_id": "исполнитель (staff.id)",
    "session_id": "сессия (чат Telegram или запись встречи)",
    "chat_id": "чат Telegram (telegram_chats.id)",
    "service_id": "услуга (services.id)",
    "roadmap_id": "роадмап (roadmaps.id)",
    "stage_id": "этап роадмапа (stages.id)",
    "university_id": "вуз (universities.id)",
    "template_id": "шаблон роадмапа",
    "meeting_id": "встреча (meetings.id)",
    "note_id": "конспект (student_notes.id)",
    "intake_id": "набор активности",
    "schedule_item_id": "строка графика платежей",
    "mzk_manager_id": "МЗК — менеджер сопровождения (staff.id)",
    "is_active": "активно",
    "is_archived": "в архиве",
    "visible_to_student": "видно ученику в кабинете",
    "decision": "решение",
    "goal": "цель",
    "direction": "направление",
    "is_historical": "историческая запись (до платформы)",
}

VIEW_COLUMN_HINTS: dict[str, dict[str, str]] = {
    "students": {
        "age": "возраст", "degree_level": "уровень поступления", "specialty": "специальность/интересы",
        "group_direction": "направление группы", "additional_sphere": "доп. сфера", "gpa": "средний балл",
        "budget_per_year": "бюджет в год", "intake_year": "год поступления", "intake_season": "сезон поступления",
        "has_portal": "есть вход в кабинет ученика", "telegram_linked": "Telegram привязан",
    },
    "contracts": {
        "signed_date": "дата подписания", "contract_type": "тип договора", "pipeline_status": "статус ученика в воронке",
        "payment_plan": "план оплаты", "ielts_payment_included": "IELTS включён в оплату",
        "documents_checked_at": "документы проверены",
    },
    "contract_finance": {
        "client_remaining_amount": "остаток клиента (из Notion)", "client_remaining_date": "дата оплаты остатка",
        "remaining_date_set_at": "когда финансист поставил дату (без неё дата — заглушка)",
        "english_sum": "сумма за английский", "english_paid": "оплачено за английский",
        "up_sum": "сумма за UP (портфолио)", "up_paid": "оплачено за UP", "proforientation_sum": "сумма профориентации",
        "ielts_exam_fee": "сбор IELTS", "mentor_total_owed": "должны ментору всего", "mentor_paid": "выплачено ментору",
    },
    "contract_addenda": {
        "current_intake": "текущий набор", "new_intake": "новый набор", "transfer_start": "начало переноса",
        "transfer_end": "конец переноса", "resume_date": "возобновление", "contract_expires_at": "срок договора",
    },
    "services": {"service_type": "вид услуги", "included": "входит в договор", "assigned_mentor_id": "ментор услуги (staff.id)"},
    "mentor_assignments": {
        "country_scope": "страна в зоне ментора", "functional_zone": "функциональная зона",
        "assignment_status": "статус назначения", "assigned_at": "назначен", "first_task_due_date": "срок первой задачи",
    },
    "mentor_assignment_history": {"previous_mentor_id": "прежний ментор", "replacement_mentor_id": "новый ментор",
                                  "changed_by": "кто сменил"},
    "student_responsibilities": {"area": "область ответственности", "assigned_at": "назначен"},
    "applications": {
        "university": "вуз", "program": "программа", "submissions_planned": "подач запланировано",
        "submissions_done": "подач сделано", "submission_status": "статус подачи", "visa_status": "статус визы",
        "scholarship_target": "цель — стипендия", "is_primary": "основная подача", "lead_mentor_id": "ведущий ментор",
    },
    "student_universities": {"added_by_role": "кто добавил (роль)"},
    "documents": {
        "doc_type": "тип документа", "mime_type": "тип файла", "file_size": "размер, байт",
        "ai_description": "описание от ИИ", "is_verified": "проверен", "signature_status": "статус подписи",
        "signature_signed_at": "подписан", "uploaded_by": "кто загрузил", "uploaded_at": "когда загружен",
    },
    "portfolio_progress": {
        "vpp_group": "группа ВПП", "achievements_count": "достижений", "calls_count": "созвонов",
        "focus_areas": "фокусные области", "special_notes": "особые заметки", "focus_text": "фокус портфолио",
    },
    "student_activities": {
        "activity_title": "активность", "direction": "направление", "personal_deadline": "личный срок",
        "result_review_status": "проверка результата", "result_submitted_at": "результат сдан",
        "result_reviewed_at": "результат проверен",
    },
    "pending_insights": {"insight_type": "вид предложения", "proposed_changes": "что предлагается изменить",
                         "confidence": "уверенность ИИ", "risk_level": "риск", "reviewed_at": "когда проверено"},
    "communication_log": {"message_type": "вид события", "ai_summary": "краткое резюме", "zoom_call_date": "дата созвона",
                          "zoom_duration_min": "длительность, мин"},
    "stages": {},
    "roadmap_tasks": {
        "expected_result": "ожидаемый результат", "audience": "для кого задача (applicant — ученик)",
        "review_status": "проверка", "requires_review": "нужна проверка", "completed_at": "выполнена",
        "reviewed_at": "проверена", "review_comment": "комментарий проверки", "subtasks_total": "подзадач",
        "subtasks_done": "подзадач сделано",
    },
    "student_tasks": {
        "task_text": "текст задачи", "expected_result": "ожидаемый результат", "original_due_date": "исходный срок",
        "done_at": "выполнена", "submitted_at": "сдана", "accepted_at": "принята", "review_note": "замечания",
        "sla_due_at": "срок по SLA", "sla_penalty_color": "цвет штрафа за просрочку",
    },
    "meetings": {"meeting_type": "тип встречи", "outcome": "итог встречи", "starts_at": "начало", "ends_at": "конец",
                 "has_recording": "есть запись"},
    "note_sessions": {"language": "язык", "started_at": "начало записи", "ended_at": "конец записи",
                      "bot_provider": "бот записи", "bot_status": "статус бота", "quality": "качество записи"},
    "note_transcripts": {"sequence_no": "номер фрагмента", "speaker": "кто говорит", "timestamp": "время фрагмента"},
    "student_notes": {
        "summary_markdown": "конспект для команды", "student_summary_markdown": "версия для ученика",
        "source_kind": "откуда конспект", "is_important": "важный", "published_to_student": "опубликован ученику",
        "published_at": "когда опубликован", "reviewed_by": "кто проверил", "reviewed_at": "когда проверен",
    },
    "telegram_chats": {"chat_type": "тип чата", "session_status": "статус привязки", "opened_at": "привязан",
                       "closed_at": "отвязан"},
    "telegram_messages": {"sent_by_user_id": "сотрудник-отправитель (staff.id)", "is_staff": "написал сотрудник",
                          "sender_name": "имя отправителя в Telegram", "message_type": "вид сообщения"},
    "payments": {"paid_at": "дата оплаты", "method": "способ оплаты", "cancelled_at": "отменён",
                 "reconciled_at": "сверен"},
    "payment_schedule_items": {"after_offer": "после оффера (без срока)", "cancelled_at": "отменена",
                               "paid_amount": "сколько закрыто оплатами (payment_allocations)"},
    "debt_actions": {"channel": "канал связи", "promise_date": "обещал оплатить", "promise_amount": "обещанная сумма",
                     "actor_id": "кто работал с долгом"},
    "refund_cases": {"level": "уровень", "opened_at": "открыт", "resolved_at": "решён", "approved_amount": "одобрено"},
    "service_acts": {"file_name": "файл", "generated_at": "сформирован", "shared_at": "отправлен"},
    "staff": {"mentor_specialties": "специализации", "telegram_linked": "Telegram привязан",
              "last_login_at": "последний вход"},
    "mentor_stage_rewards": {"stage": "этап", "computed_amount": "начислено", "stage_pct_applied": "процент этапа",
                             "accepted": "принято", "accepted_at": "когда принято"},
    "mentor_task_penalties": {"task_id": "задача", "color": "цвет штрафа", "recorded_at": "записан",
                              "contested": "оспорен"},
    "mzk_quality_scores": {"period_year": "год", "period_month": "месяц", "valid_reviews_count": "засчитанных отзывов",
                           "positive_reviews_count": "положительных", "score_pct": "оценка, %",
                           "bonus_amount": "бонус", "disqualified": "дисквалифицирован", "approved_at": "утверждено",
                           "computed_at": "посчитано"},
    "user_checkins": {"checkin_date": "дата", "checked_in_at": "время отметки"},
    "complaints": {"applicant_type": "кто обратился", "category": "категория", "subject": "тема", "body": "текст",
                   "final_answer": "ответ", "assigned_to": "ответственный", "first_response_at": "первый ответ",
                   "resolved_at": "решено", "is_sla_breached": "нарушен SLA", "risk_level": "риск"},
    "status_history": {"entity_type": "что меняли", "entity_id": "id объекта", "field_changed": "поле",
                       "old_value": "было", "new_value": "стало", "changed_by": "кто", "changed_at": "когда"},
    "audit_log": {"action": "событие", "actor_user_id": "кто", "target_user_id": "над кем", "target_type": "объект",
                  "target_id": "id объекта"},
    "notion_snapshots": {"notion_url": "ссылка в Notion", "normalized_data": "поля карточки Notion",
                         "notion_last_edited_at": "правка в Notion", "synced_at": "синхронизировано"},
    "intake_submissions": {"submitted_at": "анкета отправлена", "manager_name": "менеджер из анкеты"},
    "security_incidents": {"owner_id": "ответственный", "resolved_at": "решён", "closed_at": "закрыт"},
    "knowledge_articles": {"category": "раздел", "body_html": "текст (HTML)", "source_notion_url": "ссылка в Notion",
                           "synced_at": "обновлено"},
    "universities": {"world_ranking": "место в мировом рейтинге", "tuition_range": "стоимость обучения",
                     "has_grants": "есть гранты", "has_grants_status": "статус грантов", "grant_note": "о грантах",
                     "deadline_note": "о дедлайнах", "website": "сайт"},
    "scholarships": {"country_id": "страна", "requirements": "требования"},
    "countries": {"code": "код страны", "vpp_required": "нужен ВПП", "submission_deadline_notes": "о дедлайнах подачи"},
    "roadmap_templates": {"revision": "версия"},
    "activities": {"organizer": "организатор", "eligibility": "кто может участвовать",
                   "experience_type": "тип опыта"},
}


@lru_cache(maxsize=None)
def _view_columns(sql: str) -> tuple[str, ...]:
    tree = sqlglot.parse_one(sql, read="postgres")
    return tuple(e.alias_or_name for e in tree.expressions)


def view_columns(view: ViewDef) -> list[dict]:
    hints = VIEW_COLUMN_HINTS.get(view.name, {})
    enums = _enum_values()
    out = []
    for col in _view_columns(view.sql):
        item = {"column": col, "hint": hints.get(col) or COLUMN_HINTS.get(col, "")}
        for table in view.tables:
            values = enums.get((table, col))
            if values:
                item["values"] = values
                break
        out.append(item)
    return out


@lru_cache(maxsize=1)
def _enum_values() -> dict[tuple[str, str], list[str]]:
    import app.models  # noqa: F401
    from app.core.database import Base

    out = {}
    for name, table in Base.metadata.tables.items():
        for c in table.columns:
            enums = getattr(c.type, "enums", None)
            if enums:
                out[(name, c.name)] = list(enums)
    return out


# Страницы платформы: (темы, строка). Тема "*" — всегда.
PAGE_LINES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("students", "team", "howto"), "- /workspace/students — ученики; /workspace/students/{id} — карточка ученика (профиль, "
     "команда, задачи, документы, заметки, роадмап); /students/distribution — распределение по менторам"),
    (("telegram", "howto"), "- /telegram-inbox/{chat_id} — Telegram-чат ученика; /workspace/chat — чаты"),
    (("meetings", "howto"), "- /workspace/meetings — встречи; /workspace/meetings/notes/{id} — конспект; "
     "/workspace/meetings/session/{id} — запись"),
    (("tasks", "howto"), "- /workspace/tasks, /workspace/my-tasks, /workspace/review — задачи и проверка; "
     "/workspace/roadmap — роадмапы"),
    (("admissions", "howto"), "- /workspace/activities — Portfolio UP; /workspace/universities, /workspace/countries — справочники"),
    (("finance", "howto"), "- /finance, /finance/contracts/{id}, /finance/calendar — финансы (только с доступом к финансам)"),
    (("team", "howto"), "- /workspace/complaints — обращения; /workspace/mzk-quality — качество МЗК; "
     "/workspace/mentor-rewards — вознаграждения"),
    (("team", "howto"), "- /workspace/checkins — отметки команды; /knowledge-base — база знаний; /settings/users, "
     "/settings/permissions — настройки (админ)"),
)

PAGES = "Разделы платформы (ссылки в ответах — относительные пути):\n" + "\n".join(line for _, line in PAGE_LINES) + "\n"

PROCESS_BLOCKS: dict[str, str] = {
    "path": """\
- Путь ученика: анкета (intake_submissions) → договор (contracts, pipeline_status) → назначение команды
  (mentor_assignments: lead — ведущий ментор, mzk — менеджер сопровождения, ielts/sat/portfolio/visa…) →
  роадмап по стране и году (roadmaps → stages → roadmap_tasks) → встречи (meetings) с записью ботом
  (note_sessions → note_transcripts) и конспектом (student_notes) → подачи (applications) → оффер → виза.""",
    "pipeline": """\
- pipeline_status: active_work — в работе; on_visa — на визе; paused — пауза; completed_admitted — поступил;
  refund — возврат; unpaid — не оплачено; problem — проблемный; changed_mind/lost_applicant — отказался.""",
    "tasks": """\
- Задачи: student_tasks — поручения ученику/ментору со сроком и SLA (просрочка → штраф ментору:
  жёлтый/оранжевый/красный); roadmap_tasks — шаги роадмапа (audience=applicant — для ученика).""",
    "telegram": """\
- Telegram: у каждого ученика групповой чат с ботом; сообщения сохраняются в telegram_messages
  (is_staff — ответ сотрудника). Голосовые расшифровываются в текст.""",
    "finance": """\
- Финансы: график платежей (payment_schedule_items) и оплаты (payments, type=client_payment);
  долг — строка графика со сроком в прошлом, оплаченная не полностью. Финансы видит только роль с доступом к финансам.""",
    "notion": "- Notion — справочная копия: платформа не меняет там ручные поля.",
    "roles": """\
Роли: admin — всё; academic_head — руководитель академического отдела; mzk_manager — менеджер
сопровождения клиентов; mentor — ментор (видит своих учеников); finance_manager — финансист.""",
}

TOPIC_BLOCKS: dict[str, tuple[str, ...]] = {
    "students": ("path", "pipeline", "roles"),
    "telegram": ("telegram",),
    "meetings": ("path",),
    "tasks": ("tasks",),
    "finance": ("finance", "pipeline"),
    "admissions": ("path",),
    "team": ("roles",),
    "howto": ("path", "tasks", "telegram", "notion", "roles"),
    "export": (),
}

PROCESSES = "Как устроена работа:\n" + "\n".join(PROCESS_BLOCKS.values()) + "\n"


def build_topic_map(topic: str, view_names: set[str]) -> str:
    """Короткий справочник для режима small: только блоки, страницы и views темы."""
    blocks = [PROCESS_BLOCKS[b] for b in TOPIC_BLOCKS.get(topic, ())]
    pages = [line for topics, line in PAGE_LINES if topic in topics]
    lines = []
    if blocks:
        lines.append("Как устроена работа:\n" + "\n".join(blocks))
    if pages:
        lines.append("Разделы платформы (ссылки — относительные пути):\n" + "\n".join(pages))
    views = [v for v in VIEWS if v.name in view_names]
    if views:
        lines.append("Данные (views):")
        for view in views:
            cols = []
            for c in view_columns(view):
                part = c["column"]
                if c.get("values"):
                    part += "{" + "|".join(c["values"]) + "}"
                cols.append(part)
            lines.append(f"- {view.name}: {view.description} Колонки: {', '.join(cols)}")
    return "\n".join(lines)


def build_platform_map(view_names: set[str] | None = None) -> str:
    """Текст справочника. view_names — только доступные пользователю views."""
    lines = [PROCESSES, PAGES, "Данные для run_sql — views схемы assistant (видимость уже учтена в самих views):"]
    for view in VIEWS:
        if view_names is not None and view.name not in view_names:
            continue
        cols = []
        for c in view_columns(view):
            part = c["column"]
            if c.get("values"):
                part += "{" + "|".join(c["values"]) + "}"
            cols.append(part)
        lines.append(f"- {view.name}: {view.description} Колонки: {', '.join(cols)}")
    return "\n".join(lines)
