"""Семантический слой метрик: модель не пишет SQL.

Модель вызывает query_metric(metric, group_by, filters, period, show) с
параметрами из закрытых списков, а код по описанию метрики собирает SELECT
по views схемы assistant. Запрос выполняется тем же sql_tool.execute под
ролью tte_assistant_ro, так что права и «мои ученики» соблюдаются фильтрами
самих views — новых путей к базе нет.

Значения пользователя попадают в SQL только литералами sqlglot (экранирование)
или числами после int(); выражения — только из описания метрики.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache

from sqlglot import exp

from app.core.config import settings
from app.core.permissions import Action
from app.services.assistant.periods import PRESETS, resolve_period
from app.services.assistant.registry import ToolError

MAX_GROUP_BY = 2
# Значение фильтра «не указан»: «кто без ведущего ментора / без страны / без МЗК».
NONE_VALUES = {"none", "null", "нет", "не указан", "не указано", "не указана", "без", "пусто", "empty"}
MAX_TOP_N = 50
TODAY = "{today}"  # подставляется датой «сегодня» в часовом поясе компании


@dataclass(frozen=True)
class Dimension:
    key: str
    title: str
    # Выражение для фильтра (в FROM-контексте метрики).
    sql: str
    # Нужные для разреза ключи Metric.joins.
    joins: tuple[str, ...] = ()
    # Закрытый список значений; None — свободный текст.
    values: tuple[str, ...] | None = None
    # eq | ilike | person | student | bool | int | responsible (человек → его ученики по правилу
    # общей базы) | country_any (заявка в эту страну, как фильтр «Страна» общей базы)
    match: str = "eq"
    # Выражение для группировки, если отличается от фильтра (имя вместо id).
    label_sql: str | None = None
    # text | month | day | year — для сортировки по времени.
    kind: str = "text"
    hint: str = ""
    # Только фильтр: по нему нельзя группировать.
    groupable: bool = True

    @property
    def group_sql(self) -> str:
        return self.label_sql or self.sql


@dataclass(frozen=True)
class Metric:
    key: str
    title: str
    description: str
    view: str
    alias: str
    aggregates: dict[str, tuple[str, str]]  # ключ → (SQL, подпись)
    default_agg: str
    dimensions: tuple[Dimension, ...]
    joins: dict[str, str] = field(default_factory=dict)
    time_column: str | None = None
    time_title: str = ""
    # date — колонка-дата; ts — timestamptz (границы в часовом поясе компании).
    time_kind: str = "ts"
    base_where: tuple[str, ...] = ()
    # Фильтры по умолчанию, если пользователь не задал этот разрез сам.
    defaults: dict[str, str] = field(default_factory=dict)
    permission: tuple[str, Action] = ("assistant", Action.view)
    # Режим «список»: колонки (SQL AS имя) и сортировка.
    list_columns: tuple[tuple[str, str, str], ...] = ()  # (SQL, имя, подпись)
    list_order: str = ""
    list_joins: tuple[str, ...] = ()
    # Валюта для сумм: выражение (если одна валюта в группе) — показ денег.
    money: bool = False

    def dim(self, key: str) -> Dimension:
        for d in self.dimensions:
            if d.key == key:
                return d
        raise ToolError(
            f"У метрики {self.key} нет разреза «{key}». Доступны: {', '.join(d.key for d in self.dimensions)}"
        )


def _enum(table: str, column: str) -> tuple[str, ...]:
    from app.services.assistant.platform_map import _enum_values

    values = _enum_values().get((table, column))
    if not values:
        raise RuntimeError(f"Нет перечисления {table}.{column}")
    return tuple(values)


def _month(col: str, kind: str) -> str:
    if kind == "date":
        return f"to_char({col}, 'YYYY-MM')"
    return f"to_char({col} AT TIME ZONE '{settings.COMPANY_TIMEZONE}', 'YYYY-MM')"


def _day(col: str, kind: str) -> str:
    if kind == "date":
        return f"({col})::date"
    return f"({col} AT TIME ZONE '{settings.COMPANY_TIMEZONE}')::date"


# Русские синонимы значений: модель (и пользователь) часто пишут по-русски.
SYNONYMS: dict[str, dict[str, str]] = {
    "pipeline_status": {
        "в работе": "active_work", "активные": "active_work", "работа": "active_work",
        "на визе": "on_visa", "виза": "on_visa", "пауза": "paused", "на паузе": "paused",
        "поступил": "completed_admitted", "поступили": "completed_admitted", "завершён": "completed_admitted",
        "передумал": "changed_mind", "отказался": "lost_applicant", "возврат": "refund",
        "не оплачено": "unpaid", "неоплата": "unpaid", "проблемный": "problem", "проблемные": "problem",
        "пересдача ielts": "ielts_retake", "повторная подача": "reapplication", "приостановлен": "suspended",
        "без статуса": "no_status",
    },
    "degree_level": {"бакалавриат": "undergraduate", "бакалавр": "undergraduate", "магистратура": "masters",
                     "магистр": "masters", "фаундейшн": "foundation", "foundation": "foundation"},
    "intake_season": {"осень": "fall", "осенний": "fall", "весна": "spring", "весенний": "spring"},
    "status": {
        "открыта": "open", "открытые": "open", "в работе": "in_progress", "на проверке": "submitted",
        "сдана": "submitted", "на доработке": "needs_revision", "принята": "accepted", "просрочена": "overdue",
        "отменена": "cancelled", "выполнена": "done", "готово": "done", "запланирована": "scheduled",
        "проведена": "completed", "отменён": "cancelled", "черновик": "draft", "одобрен": "approved",
        "оплачен": "paid", "оплачено": "paid", "ожидает": "pending", "новая": "new", "закрыта": "closed",
        "отвечена": "answered", "запланировано": "planned",
    },
    "type": {"оплата клиента": "client_payment", "оплаты клиентов": "client_payment",
             "выплата ментору": "mentor_payout", "английский": "english_payment", "возврат": "client_refund"},
    "method": {"каспи": "kaspi", "банк": "bank", "наличные": "cash", "другое": "other"},
    "submission_status": {"не начата": "not_started", "готовим документы": "documents_prep",
                          "подана": "submitted", "оффер": "offer_received", "отказ": "rejected",
                          "зачислен": "enrolled"},
    "visa_status": {"не начата": "not_started", "подана": "applied", "получена": "received", "отказ": "refused"},
    "review_status": {"на проверке": "pending", "одобрена": "approved", "возвращена": "returned"},
    "audience": {"ученику": "applicant", "ученик": "applicant", "ментору": "coordinator"},
    "role": {"ведущий": "lead", "ведущий ментор": "lead", "мзк": "mzk"},
}


# Страна в заявках пишется вручную и вразнобой — словарь синонимов общий со всей платформой.
from app.services.platform_query.team import active_member_sql as TEAM_SQL  # noqa: E402,N812
from app.services.student_countries import COUNTRY_ALIASES, canonical_country, country_sql  # noqa: E402,F401


WORK_STATUS = "{work_status}"


def work_status_values(statuses: dict) -> str:
    """Производная таблица ws(student_id, pipeline_status) из словаря статусов."""
    rows = [f"({lit(str(sid))}::uuid, {lit(str(st))})" for sid, st in statuses.items()
            if re.fullmatch(r"[a-z_]+", str(st))]
    if not rows:
        return "(SELECT NULL::uuid AS student_id, NULL::text AS pipeline_status WHERE FALSE) ws"
    return f"(VALUES {', '.join(rows)}) AS ws(student_id, pipeline_status)"


@lru_cache(maxsize=4)
def _team_names(role: str) -> str:
    """Имена участников команды ученика в роли — подзапросом, без размножения строк списка."""
    return (f"(SELECT string_agg(DISTINCT st.name, ', ') FROM mentor_assignments tm JOIN staff st ON st.id = tm.mentor_id "
            f"WHERE tm.student_id = s.id AND tm.role = '{role}' AND {TEAM_SQL('tm')})")


def metrics() -> dict[str, Metric]:
    closed_tasks = "('done', 'accepted', 'cancelled')"
    m: dict[str, Metric] = {}

    m["students"] = Metric(
        key="students", title="Ученики", view="students", alias="s",
        description="ученики (по умолчанию без архива)",
        aggregates={"count": ("count(DISTINCT s.id)", "Учеников")}, default_agg="count",
        time_column="s.created_at", time_title="добавлены в платформу",
        joins={
            "contract": "LEFT JOIN contracts c ON c.student_id = s.id",
            "roadmap": "LEFT JOIN roadmaps r ON r.student_id = s.id AND r.status = 'active'",
            # Основная страна — как во всей платформе (services/student_countries.py): заявка с
            # is_primary, иначе первая; одна страна на ученика, без задвоения.
            "primary_country": "LEFT JOIN LATERAL (SELECT a.country FROM applications a WHERE a.student_id = s.id "
                               "AND COALESCE(a.country, '') <> '' ORDER BY a.is_primary DESC NULLS LAST, a.id "
                               "LIMIT 1) pc ON TRUE",
            # Команда ученика — как фильтр «Ответственный» в общей базе (endpoints/students.py):
            # активное назначение с человеком, без плейсхолдеров «required». МЗК — тоже из команды,
            # а не из договора: на проде 04.12.2026 в договоре МЗК был у 85 из 224 учеников 2027.
            "lead": f"LEFT JOIN mentor_assignments ma ON ma.student_id = s.id AND ma.role = 'lead' AND {TEAM_SQL('ma')}",
            "lead_staff": "LEFT JOIN staff lm ON lm.id = ma.mentor_id",
            "mzk": f"LEFT JOIN mentor_assignments mza ON mza.student_id = s.id AND mza.role = 'mzk' AND {TEAM_SQL('mza')}",
            "mzk_staff": "LEFT JOIN staff mz ON mz.id = mza.mentor_id",
            # Статус работы как в колонке «Статус» общей базы (Notion → иначе договор) — считается
            # в Python (platform_query.students.status_by_student) и подставляется списком VALUES.
            "work_status": "LEFT JOIN " + WORK_STATUS + " ON ws.student_id = s.id",
        },
        dimensions=(
            Dimension("intake_year", "Год поступления", "s.intake_year", match="int", kind="year"),
            Dimension("intake_season", "Сезон", "s.intake_season", values=_enum("students", "intake_season")),
            Dimension("degree_level", "Уровень", "s.degree_level", values=_enum("students", "degree_level")),
            Dimension("city", "Город", "s.city", match="ilike"),
            Dimension("country", "Страна", "s.id", joins=("primary_country",), match="country_any",
                      label_sql=country_sql("pc.country"),
                      hint="фильтр — любая заявка в страну (как в общей базе); разбивка — по основной заявке"),
            Dimension("roadmap_country", "Страна роадмапа", "r.country_name", joins=("roadmap",), match="ilike",
                      hint="только если прямо спросили про роадмап"),
            Dimension("pipeline_status", "Статус", "COALESCE(ws.pipeline_status, 'no_status')",
                      joins=("work_status",), values=_enum("contracts", "pipeline_status"),
                      hint="статус работы, как в общей базе"),
            Dimension("responsible", "Ответственный", "s.id", match="responsible", groupable=False,
                      hint="«ученики <человека>» в любой роли — как фильтр «Ответственный» в общей базе"),
            Dimension("lead_mentor", "Ведущий ментор", "ma.mentor_id", joins=("lead", "lead_staff"),
                      match="person", label_sql="lm.name"),
            Dimension("mzk_manager", "МЗК", "mza.mentor_id", joins=("mzk", "mzk_staff"),
                      match="person", label_sql="mz.name", hint="МЗК из команды ученика, как в общей базе"),
            Dimension("archived", "В архиве", "s.is_archived", match="bool"),
            Dimension("has_portal", "Есть кабинет", "s.has_portal", match="bool"),
            Dimension("telegram_linked", "Telegram привязан", "s.telegram_linked", match="bool"),
            Dimension("created_month", "Месяц добавления", _month("s.created_at", "ts"), kind="month"),
        ),
        defaults={"archived": "false"},
        permission=("students", Action.view),
        list_columns=(("s.id", "student_id", ""), ("s.full_name", "student", "Ученик"),
                      ("s.intake_year", "intake_year", "Год"),
                      (country_sql("pc.country"), "country", "Страна"),
                      (_team_names("mzk"), "mzk_manager", "МЗК"), (_team_names("lead"), "lead_mentor", "Ведущий ментор")),
        list_order="s.full_name", list_joins=("primary_country",),
    )

    m["contracts"] = Metric(
        key="contracts", title="Договоры", view="contracts", alias="c",
        description="договоры (без сумм)",
        aggregates={"count": ("count(DISTINCT c.id)", "Договоров")}, default_agg="count",
        time_column="c.signed_date", time_title="подписаны", time_kind="date",
        joins={"student": "JOIN students s ON s.id = c.student_id",
               "mzk": f"LEFT JOIN mentor_assignments mza ON mza.student_id = c.student_id AND mza.role = 'mzk' "
                      f"AND {TEAM_SQL('mza')}",
               "mzk_staff": "LEFT JOIN staff mz ON mz.id = mza.mentor_id"},
        dimensions=(
            Dimension("pipeline_status", "Статус договора", "c.pipeline_status",
                      values=_enum("contracts", "pipeline_status")),
            Dimension("contract_type", "Тип договора", "c.contract_type"),
            Dimension("mzk_manager", "МЗК", "mza.mentor_id", joins=("mzk", "mzk_staff"), match="person",
                      label_sql="mz.name", hint="МЗК из команды ученика, как в общей базе"),
            Dimension("signed_month", "Месяц подписания", _month("c.signed_date", "date"), kind="month"),
            Dimension("intake_year", "Год поступления", "s.intake_year", joins=("student",), match="int",
                      kind="year"),
        ),
        permission=("students", Action.view),
        list_columns=(("c.student_id", "student_id", ""), ("s.full_name", "student", "Ученик"),
                      ("c.number", "number", "Номер"), ("c.signed_date", "signed_date", "Подписан"),
                      ("c.pipeline_status", "pipeline_status", "Статус")),
        list_order="c.signed_date DESC NULLS LAST", list_joins=("student",),
    )

    m["contract_money"] = Metric(
        key="contract_money", title="Суммы договоров", view="contract_finance", alias="cf",
        description="стоимость договоров и остаток клиента",
        aggregates={"sum_amount": ("sum(cf.amount)", "Сумма договоров"),
                    "sum_remaining": ("sum(cf.client_remaining_amount)", "Остаток клиентов"),
                    "count": ("count(*)", "Договоров")},
        default_agg="sum_amount", money=True,
        joins={"contract": "JOIN contracts c ON c.id = cf.contract_id",
               "student": "JOIN students s ON s.id = cf.student_id"},
        dimensions=(
            Dimension("currency", "Валюта", "cf.currency"),
            Dimension("pipeline_status", "Статус договора", "c.pipeline_status", joins=("contract",),
                      values=_enum("contracts", "pipeline_status")),
            Dimension("intake_year", "Год поступления", "s.intake_year", joins=("student",), match="int",
                      kind="year"),
        ),
        permission=("finance_desk", Action.view),
    )

    m["payments"] = Metric(
        key="payments", title="Платежи", view="payments", alias="p",
        description="платежи (по умолчанию оплаченные оплаты клиентов)",
        aggregates={"sum": ("sum(p.amount)", "Сумма"), "count": ("count(*)", "Платежей")},
        default_agg="sum", money=True,
        time_column="p.paid_at", time_title="дата оплаты", time_kind="date",
        joins={"student": "JOIN students s ON s.id = p.student_id"},
        dimensions=(
            Dimension("type", "Тип", "p.type", values=_enum("payments", "type")),
            Dimension("method", "Способ", "p.method", values=_enum("payments", "method")),
            Dimension("status", "Статус", "p.status", values=_enum("payments", "status")),
            Dimension("currency", "Валюта", "p.currency"),
            Dimension("month", "Месяц", _month("p.paid_at", "date"), kind="month"),
            Dimension("day", "День", _day("p.paid_at", "date"), kind="day"),
            Dimension("student", "Ученик", "p.student_id", joins=("student",), match="student",
                      label_sql="s.full_name"),
        ),
        defaults={"status": "paid", "type": "client_payment"},
        permission=("finance_desk", Action.view),
        list_columns=(("p.student_id", "student_id", ""), ("s.full_name", "student", "Ученик"),
                      ("p.paid_at", "paid_at", "Дата"), ("p.amount", "amount", "Сумма"),
                      ("p.currency", "currency", "Валюта"), ("p.method", "method", "Способ")),
        list_order="p.paid_at DESC NULLS LAST", list_joins=("student",),
    )

    days_overdue = f"({TODAY} - ps.due_date)"
    m["debts"] = Metric(
        key="debts", title="Долги клиентов", view="payment_schedule_items", alias="ps",
        description="просроченные неоплаченные строки графика платежей (долг = сумма − оплачено)",
        aggregates={"sum_debt": ("sum(ps.amount - ps.paid_amount)", "Долг"), "count": ("count(*)", "Просрочек")},
        default_agg="sum_debt", money=True,
        time_column="ps.due_date", time_title="срок оплаты", time_kind="date",
        base_where=("ps.cancelled_at IS NULL", "ps.paid_amount < ps.amount", f"ps.due_date < {TODAY}"),
        joins={"student": "JOIN students s ON s.id = ps.student_id"},
        dimensions=(
            Dimension("kind", "Вид платежа", "ps.kind", values=_enum("payment_schedule_items", "kind")),
            Dimension("currency", "Валюта", "ps.currency"),
            Dimension("bucket", "Просрочка", f"CASE WHEN {days_overdue} <= 30 THEN '0–30' "
                      f"WHEN {days_overdue} <= 60 THEN '31–60' ELSE '60+' END",
                      values=("0–30", "31–60", "60+")),
            Dimension("due_month", "Месяц срока", _month("ps.due_date", "date"), kind="month"),
            Dimension("student", "Ученик", "ps.student_id", joins=("student",), match="student",
                      label_sql="s.full_name"),
        ),
        permission=("finance_desk", Action.view),
        list_columns=(("ps.student_id", "student_id", ""), ("s.full_name", "student", "Ученик"),
                      ("COALESCE(ps.label, ps.kind)", "item", "Платёж"), ("ps.due_date", "due_date", "Срок"),
                      ("ps.amount - ps.paid_amount", "debt", "Долг"), ("ps.currency", "currency", "Валюта")),
        list_order="ps.due_date", list_joins=("student",),
    )

    m["student_tasks"] = Metric(
        key="student_tasks", title="Задачи (поручения)", view="student_tasks", alias="t",
        description="поручения ученику/ментору со сроком и SLA",
        aggregates={"count": ("count(*)", "Задач")}, default_agg="count",
        time_column="t.due_date", time_title="срок", time_kind="ts",
        joins={"assignee_staff": "LEFT JOIN staff a ON a.id = t.assignee_id",
               "student": "LEFT JOIN students s ON s.id = t.student_id"},
        dimensions=(
            Dimension("status", "Статус", "t.status", values=_enum("student_tasks", "status")),
            Dimension("assignee", "Исполнитель", "t.assignee_id", joins=("assignee_staff",), match="person",
                      label_sql="a.name"),
            Dimension("overdue", "Просрочена", f"(t.due_date < {TODAY} AND t.status NOT IN {closed_tasks})",
                      match="bool"),
            Dimension("penalty_color", "Цвет штрафа", "t.sla_penalty_color"),
            Dimension("student", "Ученик", "t.student_id", joins=("student",), match="student",
                      label_sql="s.full_name"),
        ),
        permission=("tasks", Action.view),
        list_columns=(("t.student_id", "student_id", ""), ("s.full_name", "student", "Ученик"),
                      ("left(t.task_text, 120)", "task", "Задача"), ("t.due_date", "due_date", "Срок"),
                      ("t.status", "status", "Статус"), ("a.name", "assignee", "Исполнитель")),
        list_order="t.due_date NULLS LAST", list_joins=("student", "assignee_staff"),
    )

    m["roadmap_tasks"] = Metric(
        key="roadmap_tasks", title="Задачи роадмапа", view="roadmap_tasks", alias="rt",
        description="шаги роадмапов учеников",
        aggregates={"count": ("count(*)", "Задач")}, default_agg="count",
        time_column="rt.due_date", time_title="срок", time_kind="date",
        joins={"assignee_staff": "LEFT JOIN staff a ON a.id = rt.assignee_id",
               "student": "LEFT JOIN students s ON s.id = rt.student_id"},
        dimensions=(
            Dimension("status", "Статус", "rt.status", values=_enum("roadmap_tasks", "status")),
            Dimension("review_status", "Проверка", "rt.review_status", values=_enum("roadmap_tasks", "review_status")),
            Dimension("audience", "Для кого", "rt.audience", values=_enum("roadmap_tasks", "audience")),
            Dimension("overdue", "Просрочена", f"(rt.due_date < {TODAY} AND rt.status <> 'done')", match="bool"),
            Dimension("assignee", "Исполнитель", "rt.assignee_id", joins=("assignee_staff",), match="person",
                      label_sql="a.name"),
            Dimension("student", "Ученик", "rt.student_id", joins=("student",), match="student",
                      label_sql="s.full_name"),
        ),
        permission=("roadmaps", Action.view),
        list_columns=(("rt.student_id", "student_id", ""), ("s.full_name", "student", "Ученик"),
                      ("rt.title", "task", "Задача"), ("rt.due_date", "due_date", "Срок"),
                      ("rt.status", "status", "Статус")),
        list_order="rt.due_date NULLS LAST", list_joins=("student",),
    )

    m["meetings"] = Metric(
        key="meetings", title="Встречи", view="meetings", alias="m",
        description="встречи (созвоны) с учениками",
        aggregates={"count": ("count(*)", "Встреч")}, default_agg="count",
        time_column="m.starts_at", time_title="время встречи",
        joins={"mentor_staff": "LEFT JOIN staff mm ON mm.id = m.mentor_id",
               "student": "LEFT JOIN students s ON s.id = m.student_id"},
        dimensions=(
            Dimension("mentor", "Ментор", "m.mentor_id", joins=("mentor_staff",), match="person", label_sql="mm.name"),
            Dimension("meeting_type", "Тип", "m.meeting_type", values=_enum("meetings", "meeting_type")),
            Dimension("status", "Статус", "m.status", values=_enum("meetings", "status")),
            Dimension("has_recording", "Есть запись", "m.has_recording", match="bool"),
            Dimension("month", "Месяц", _month("m.starts_at", "ts"), kind="month"),
            Dimension("student", "Ученик", "m.student_id", joins=("student",), match="student",
                      label_sql="s.full_name"),
        ),
        permission=("meetings", Action.view),
        list_columns=(("m.student_id", "student_id", ""), ("s.full_name", "student", "Ученик"),
                      ("m.title", "title", "Встреча"), ("m.starts_at", "starts_at", "Когда"),
                      ("m.status", "status", "Статус"), ("mm.name", "mentor", "Ментор")),
        list_order="m.starts_at DESC", list_joins=("student", "mentor_staff"),
    )

    m["messages"] = Metric(
        key="messages", title="Сообщения Telegram", view="telegram_messages", alias="tm",
        description="сообщения в Telegram-чатах (только количество)",
        aggregates={"count": ("count(*)", "Сообщений"), "chats": ("count(DISTINCT tm.chat_id)", "Чатов")},
        default_agg="count",
        time_column="tm.created_at", time_title="отправлено",
        joins={"student": "LEFT JOIN students s ON s.id = tm.student_id"},
        dimensions=(
            Dimension("is_staff", "От сотрудника", "tm.is_staff", match="bool"),
            Dimension("message_type", "Тип", "tm.message_type", values=_enum("telegram_messages", "message_type")),
            Dimension("student", "Ученик", "tm.student_id", joins=("student",), match="student",
                      label_sql="s.full_name"),
            Dimension("day", "День", _day("tm.created_at", "ts"), kind="day"),
            Dimension("month", "Месяц", _month("tm.created_at", "ts"), kind="month"),
        ),
        permission=("telegram_chats", Action.view),
    )

    m["notes"] = Metric(
        key="notes", title="Конспекты встреч", view="student_notes", alias="n",
        description="конспекты встреч",
        aggregates={"count": ("count(*)", "Конспектов")}, default_agg="count",
        time_column="n.created_at", time_title="созданы",
        joins={"student": "LEFT JOIN students s ON s.id = n.student_id"},
        dimensions=(
            Dimension("status", "Статус", "n.status", values=_enum("student_notes", "status")),
            Dimension("source_kind", "Источник", "n.source_kind"),
            Dimension("published_to_student", "Опубликован ученику", "n.published_to_student", match="bool"),
            Dimension("is_important", "Важный", "n.is_important", match="bool"),
            Dimension("student", "Ученик", "n.student_id", joins=("student",), match="student",
                      label_sql="s.full_name"),
            Dimension("month", "Месяц", _month("n.created_at", "ts"), kind="month"),
        ),
        permission=("notes", Action.manage),
    )

    m["applications"] = Metric(
        key="applications", title="Подачи в вузы", view="applications", alias="a",
        description="подачи в вузы и визы",
        aggregates={"count": ("count(*)", "Подач"), "students": ("count(DISTINCT a.student_id)", "Учеников")},
        default_agg="count",
        time_column="a.deadline", time_title="дедлайн", time_kind="date",
        joins={"student": "LEFT JOIN students s ON s.id = a.student_id"},
        dimensions=(
            Dimension("country", "Страна", country_sql("a.country"), match="ilike"),
            Dimension("university", "Вуз", "a.university", match="ilike"),
            Dimension("submission_status", "Статус подачи", "a.submission_status",
                      values=_enum("applications", "submission_status")),
            Dimension("visa_status", "Виза", "a.visa_status", values=_enum("applications", "visa_status")),
            Dimension("intake_year", "Год поступления", "s.intake_year", joins=("student",), match="int",
                      kind="year"),
        ),
        permission=("applications", Action.view),
        list_columns=(("a.student_id", "student_id", ""), ("s.full_name", "student", "Ученик"),
                      ("a.country", "country", "Страна"), ("a.university", "university", "Вуз"),
                      ("a.deadline", "deadline", "Дедлайн"), ("a.submission_status", "submission_status", "Статус")),
        list_order="a.deadline NULLS LAST", list_joins=("student",),
    )

    m["complaints"] = Metric(
        key="complaints", title="Обращения", view="complaints", alias="cp",
        description="жалобы и рекомендации",
        aggregates={"count": ("count(*)", "Обращений")}, default_agg="count",
        time_column="cp.created_at", time_title="созданы",
        dimensions=(
            Dimension("category", "Категория", "cp.category", values=_enum("complaints", "category")),
            Dimension("status", "Статус", "cp.status", values=_enum("complaints", "status")),
            Dimension("kind", "Вид", "cp.kind"),
            Dimension("sla_breached", "SLA нарушен", "cp.is_sla_breached", match="bool"),
            Dimension("month", "Месяц", _month("cp.created_at", "ts"), kind="month"),
        ),
        permission=("complaints", Action.view),
    )

    m["mentor_load"] = Metric(
        key="mentor_load", title="Нагрузка менторов", view="mentor_assignments", alias="ma",
        description="сколько учеников у ментора по активным назначениям",
        aggregates={"students": ("count(DISTINCT ma.student_id)", "Учеников")}, default_agg="students",
        base_where=(TEAM_SQL("ma"),),
        joins={"mentor_staff": "LEFT JOIN staff ms ON ms.id = ma.mentor_id"},
        dimensions=(
            Dimension("mentor", "Ментор", "ma.mentor_id", joins=("mentor_staff",), match="person", label_sql="ms.name"),
            Dimension("role", "Роль в команде", "ma.role", values=_enum("mentor_assignments", "role")),
        ),
        permission=("users", Action.view),
    )
    return m


def metric_allowed(metric: Metric, grants: frozenset[str]) -> bool:
    resource, action = metric.permission
    return f"{resource}:{action.value}" in grants


def allowed_metrics(grants: frozenset[str]) -> list[Metric]:
    return [mt for mt in metrics().values() if metric_allowed(mt, grants)]


# ---------------------------------------------------------------- построитель


def lit(value: str) -> str:
    """Строковый литерал SQL с экранированием (sqlglot)."""
    return exp.Literal.string(str(value)).sql(dialect="postgres")


def _date_lit(d: date) -> str:
    return f"DATE {lit(d.isoformat())}"


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "да", "yes", "y", "t"):
        return True
    if text in ("false", "0", "нет", "no", "n", "f"):
        return False
    raise ToolError(f"Ожидается да/нет (true/false), получено «{value}»")


def normalize_value(dim: Dimension, value: str) -> str:
    """Значение перечисления: как есть, по синониму или ToolError со списком."""
    text = str(value).strip()
    if dim.values is None:
        return text
    if text in dim.values:
        return text
    low = text.lower()
    for v in dim.values:
        if v.lower() == low:
            return v
    syn = SYNONYMS.get(dim.key, {}).get(low)
    if syn and syn in dim.values:
        return syn
    raise ToolError(f"Недопустимое значение «{text}» для разреза {dim.key}. Допустимо: {', '.join(dim.values)}")


@dataclass
class BuiltQuery:
    sql: str
    metric: Metric
    agg: str
    group_by: list[str]
    show: str
    period_label: str
    filters_text: list[str]
    # Фильтры по умолчанию, подставленные кодом (например, без архива).
    injected_defaults: list[str] = field(default_factory=list)


def build_query(metric: Metric, *, agg: str | None = None, group_by: list[str] | None = None,
                filters: dict | None = None, period: str | None = None, date_from: date | None = None,
                date_to: date | None = None, show: str = "number", top_n: int = 20,
                resolved_ids: dict[str, list[str]] | None = None, resolved_labels: dict[str, str] | None = None,
                today: date | None = None, student_sets: dict[str, list[str]] | None = None,
                runtime_joins: dict[str, str] | None = None) -> BuiltQuery:
    """SELECT по описанию метрики. resolved_ids — UUID для фильтров person/student (их разрешает инструмент)."""
    from app.services.assistant.tools.common import today as _today

    today = today or _today()
    group_by = list(dict.fromkeys(group_by or []))
    filters = dict(filters or {})
    resolved_ids = resolved_ids or {}
    resolved_labels = resolved_labels or {}
    student_sets = student_sets or {}
    runtime_joins = runtime_joins or {}
    if len(group_by) > MAX_GROUP_BY:
        raise ToolError(f"Не больше {MAX_GROUP_BY} разрезов group_by")
    if show not in ("number", "table", "list"):
        raise ToolError("show: number | table | list")
    if group_by and show == "number":
        show = "table"
    if show == "list" and not metric.list_columns:
        raise ToolError(f"У метрики {metric.key} нет режима списка — используйте show=table с group_by")
    agg = agg or metric.default_agg
    if agg not in metric.aggregates:
        raise ToolError(f"Агрегат {agg} недоступен. Есть: {', '.join(metric.aggregates)}")
    top_n = max(1, min(int(top_n or 20), MAX_TOP_N))

    joins: list[str] = []

    def need(dim: Dimension) -> None:
        for j in dim.joins:
            if j not in joins:
                joins.append(j)

    where = [w.replace(TODAY, _date_lit(today)) for w in metric.base_where]
    filters_text: list[str] = []
    injected = set()
    for key, default in metric.defaults.items():
        if key not in filters:
            filters[key] = default
            injected.add(key)
    for key, raw in filters.items():
        dim = metric.dim(key)
        expr = dim.sql.replace(TODAY, _date_lit(today))
        need(dim)
        values = raw if isinstance(raw, list) else [raw]
        values = [v for v in values if v is not None and str(v).strip() != ""]
        if not values:
            continue
        if len(values) == 1 and str(values[0]).strip().lower() in NONE_VALUES and dim.match not in ("bool", "int"):
            if dim.match == "country_any":
                where.append(f"{expr} NOT IN (SELECT xa.student_id FROM applications xa WHERE "
                             f"{country_sql('xa.country')} IS NOT NULL)")
            elif dim.match == "responsible":
                raise ToolError("responsible: укажите человека; «без ведущего / без МЗК» — lead_mentor / mzk_manager = none")
            else:
                where.append(f"NULLIF(({expr})::text, '') IS NULL")
            filters_text.append(f"{dim.title}: не указан")
            continue
        if dim.match == "bool":
            flag = _bool(values[0])
            where.append(f"({expr}) IS {'TRUE' if flag else 'NOT TRUE'}")
            if key not in injected:
                filters_text.append(f"{dim.title}: {'да' if flag else 'нет'}")
        elif dim.match == "int":
            try:
                nums = [int(str(v).strip()) for v in values]
            except ValueError as e:
                raise ToolError(f"{dim.key}: ожидается число") from e
            where.append(f"{expr} IN ({', '.join(str(n) for n in nums)})")
            filters_text.append(f"{dim.title}: {', '.join(str(n) for n in nums)}")
        elif dim.match == "responsible":
            ids = [str(uuid.UUID(str(i))) for i in student_sets.get(key, [])]
            where.append(f"{expr} IN ({', '.join(lit(i) + '::uuid' for i in ids)})" if ids else "FALSE")
            filters_text.append(f"{dim.title}: {resolved_labels.get(key) or ', '.join(map(str, values))}")
        elif dim.match == "country_any":
            wanted = sorted({canonical_country(re.sub(r"[%_\\]", "", str(v))) for v in values} - {""})
            if wanted:
                where.append(f"{expr} IN (SELECT xa.student_id FROM applications xa WHERE "
                             f"{country_sql('xa.country')} IN ({', '.join(lit(w) for w in wanted)}))")
                filters_text.append(f"{dim.title}: {', '.join(wanted)}")
        elif dim.match in ("person", "student"):
            ids = resolved_ids.get(key)
            if not ids:
                raise ToolError(f"{dim.key}: не удалось определить, кто это")
            checked = []
            for i in ids:
                try:
                    checked.append(str(uuid.UUID(str(i))))
                except ValueError as e:
                    raise ToolError(f"{dim.key}: неверный id") from e
            where.append(f"{expr} IN ({', '.join(lit(i) + '::uuid' for i in checked)})")
            filters_text.append(f"{dim.title}: {resolved_labels.get(key) or ', '.join(map(str, values))}")
        elif dim.match == "ilike":
            parts = []
            for v in values:
                text = re.sub(r"[%_\\]", "", str(v)).strip()
                if key == "country":
                    text = canonical_country(text)
                if not text:
                    continue
                parts.append(f"{expr} ILIKE {lit('%' + text + '%')}")
            if parts:
                where.append("(" + " OR ".join(parts) + ")")
                filters_text.append(f"{dim.title}: {', '.join(str(v) for v in values)}")
        else:
            if dim.kind == "day":
                try:
                    values = [date.fromisoformat(str(v).strip()).isoformat() for v in values]
                except ValueError as e:
                    raise ToolError(f"{dim.key}: дата в формате ГГГГ-ММ-ДД") from e
            elif dim.kind == "month":
                if not all(re.fullmatch(r"\d{4}-\d{2}", str(v).strip()) for v in values):
                    raise ToolError(f"{dim.key}: месяц в формате ГГГГ-ММ")
            norm = [normalize_value(dim, v) for v in values]
            where.append(f"{expr} IN ({', '.join(lit(v) for v in norm)})")
            if key not in injected:
                from app.services.assistant.display import VALUE_LABELS
                filters_text.append(f"{dim.title}: {', '.join(VALUE_LABELS.get(str(v), str(v)) for v in norm)}")

    start, end, label = resolve_period(period, date_from, date_to)
    if start or end:
        if not metric.time_column:
            raise ToolError(f"У метрики {metric.key} нет даты — период не применяется. Уберите period.")
        col = metric.time_column
        if metric.time_kind == "date":
            if start:
                where.append(f"{col} >= {_date_lit(start)}")
            if end:
                where.append(f"{col} < {_date_lit(end + timedelta(days=1))}")
        else:
            tz = lit(settings.COMPANY_TIMEZONE)
            if start:
                where.append(f"{col} >= (CAST({lit(start.isoformat())} AS TIMESTAMP) AT TIME ZONE {tz})")
            if end:
                where.append(f"{col} < (CAST({lit((end + timedelta(days=1)).isoformat())} AS TIMESTAMP) AT TIME ZONE {tz})")
        if metric.time_title:
            label = f"{label} ({metric.time_title})"

    a = metric.alias
    agg_sql = metric.aggregates[agg][0]
    group_dims = [metric.dim(k) for k in group_by]
    for d in group_dims:
        if not d.groupable:
            raise ToolError(f"По «{d.key}» можно только фильтровать, не группировать")
        need(d)
    if show == "list":
        for j in metric.list_joins:
            if j not in joins:
                joins.append(j)

    def join_sql(j: str) -> str:
        sql_j = metric.joins[j]
        if WORK_STATUS in sql_j:
            sql_j = sql_j.replace(WORK_STATUS, runtime_joins.get("work_status") or work_status_values({}))
        return sql_j

    from_sql = f"{metric.view} {a}"
    if joins:
        from_sql += " " + " ".join(join_sql(j) for j in joins)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    if show == "number":
        currency = f", string_agg(DISTINCT {a}.currency, ', ') AS currency" if metric.money else ""
        sql = f"SELECT {agg_sql} AS value{currency} FROM {from_sql}{where_sql}"
    elif show == "table":
        if not group_dims:
            raise ToolError("Для таблицы укажите group_by (разрез)")
        select = [f"{d.group_sql.replace(TODAY, _date_lit(today))} AS {d.key}" for d in group_dims]
        if metric.money and "currency" not in group_by:
            currency_col = f"{a}.currency"
            select.append(f"string_agg(DISTINCT {currency_col}, ', ') AS currency")
        select.append(f"{agg_sql} AS value")
        positions = ", ".join(str(i + 1) for i in range(len(group_dims)))
        time_first = group_dims[0].kind in ("month", "day", "year")
        order = f"{positions}" if time_first else "value DESC NULLS LAST, 1"
        sql = (f"SELECT {', '.join(select)} FROM {from_sql}{where_sql} GROUP BY {positions} "
               f"ORDER BY {order} LIMIT {top_n}")
    else:
        cols = ", ".join(f"{c[0]} AS {c[1]}" for c in metric.list_columns)
        order_expr = metric.list_order
        filter_joins = [j for j in joins if j not in metric.list_joins]
        if filter_joins:
            # Фильтр через команду (МЗК, ментор) может дать строку на каждое назначение —
            # отбираем id подзапросом, чтобы ученик с двумя МЗК не шёл в списке дважды.
            list_from = f"{metric.view} {a}" + "".join(" " + join_sql(j) for j in metric.list_joins)
            sql = (f"SELECT {cols} FROM {list_from} WHERE {a}.id IN (SELECT {a}.id FROM {from_sql}{where_sql}) "
                   f"ORDER BY {order_expr} LIMIT {top_n}")
        else:
            sql = f"SELECT {cols} FROM {from_sql}{where_sql} ORDER BY {order_expr} LIMIT {top_n}"

    from app.services.assistant.sql_tool import validate_sql

    checked = validate_sql(sql, max_rows=MAX_TOP_N if show != "number" else 1)
    return BuiltQuery(sql=checked, metric=metric, agg=agg, group_by=group_by, show=show, period_label=label,
                      filters_text=filters_text, injected_defaults=sorted(injected))


def describe_for_model(grants: frozenset[str]) -> str:
    """Короткое описание доступных метрик для схемы инструмента."""
    lines = []
    for mt in allowed_metrics(grants):
        dims = []
        for d in mt.dimensions:
            part = d.key
            if d.values and len(d.values) <= 10:
                part += "{" + "|".join(d.values) + "}"
            if d.hint:
                part += f" ({d.hint})"
            dims.append(part)
        aggs = "/".join(mt.aggregates)
        period = "" if mt.time_column else "; без периода"
        lines.append(f"- {mt.key}: {mt.description}; agg {aggs}; разрезы: {', '.join(dims)}{period}")
    return "\n".join(lines)


__all__ = ["PRESETS", "Dimension", "Metric", "metrics", "build_query", "allowed_metrics", "describe_for_model",
           "metric_allowed", "normalize_value", "BuiltQuery", "lit"]
