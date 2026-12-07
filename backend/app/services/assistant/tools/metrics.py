"""query_metric — подсчёты через семантический слой (semantic.py), без SQL от модели."""
from __future__ import annotations

import uuid

import re

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.models.user import User
from app.services.assistant import display as fmt
from app.services.assistant import semantic, sql_tool
from app.services.assistant.periods import PRESETS
from app.services.assistant.registry import ToolContext, ToolError, ToolResult, sql_enabled, tool
from app.services.assistant.tools.common import resolve_student, row
from app.services.assistant.tools.students import resolve_staff

Period = Literal[PRESETS]  # type: ignore[valid-type]

DESCRIPTION = (
    "Посчитать что угодно по платформе: метрика + разрезы (group_by) + фильтры + период. "
    "Любые «сколько», «сумма», «у кого больше», «по странам/месяцам» — сюда. SQL писать не нужно. "
    "Значения фильтров — из списков разрезов; людей передавай меткой (U1, S1, N1) или именем. "
    "show: number — одно число, table — разбивка по group_by, list — список записей (кто именно). "
    "Таблицу и цифры пользователь увидит сам под твоим ответом."
)


class QueryMetricParams(BaseModel):
    metric: str = Field(description="Ключ метрики из списка")
    agg: str | None = Field(None, description="Агрегат метрики; по умолчанию основной")
    group_by: list[str] = Field(default_factory=list, max_length=2, description="До двух разрезов")
    filters: dict[str, str | int | bool | list[str]] = Field(
        default_factory=dict, description="Фильтры: {разрез: значение или список}")
    period: Period | None = Field(None, description="Период по дате метрики; custom — с date_from/date_to")
    date_from: date | None = None
    date_to: date | None = None
    show: Literal["number", "table", "list"] = "number"
    top_n: int = Field(20, description="Сколько строк таблицы/списка, до 50")


def _schema(user: User, grants: frozenset[str]) -> dict:
    from app.services.assistant.registry import TOOLS

    base = TOOLS["query_metric"].openai_schema()
    allowed = [m.key for m in semantic.allowed_metrics(grants)]
    props = base["parameters"]["properties"]
    props["metric"] = {"type": "string", "enum": allowed, "description": "Метрика:\n" + semantic.describe_for_model(grants)}
    return base


def _metric_available(user: User) -> bool:
    return sql_enabled(user)


async def _resolve_people(ctx: ToolContext, metric: semantic.Metric, filters: dict) -> tuple[dict, dict]:
    ids: dict[str, list[str]] = {}
    labels: dict[str, str] = {}
    for key, raw in filters.items():
        dim = metric.dim(key)
        if dim.match not in ("person", "student", "responsible"):
            continue
        values = raw if isinstance(raw, list) else [raw]
        if len(values) == 1 and str(values[0]).strip().lower() in semantic.NONE_VALUES:
            continue  # «не указан» — фильтр IS NULL, искать человека не нужно
        found_ids, names = [], []
        for v in values:
            if dim.match in ("person", "responsible"):
                user = await resolve_staff(ctx, str(v))
                if user is None:
                    raise ToolError(f"{key}: не указан сотрудник")
                found_ids.append(str(user.id))
                names.append(user.name)
            else:
                student = await resolve_student(ctx, str(v))
                found_ids.append(str(student.id))
                names.append(student.full_name)
        ids[key] = found_ids
        labels[key] = ", ".join(names)
    return ids, labels


async def _platform_inputs(ctx: ToolContext, metric: semantic.Metric, filters: dict, group_by: list[str],
                           ids: dict) -> dict:
    """То, что платформа считает в Python, — тем же кодом (services/platform_query), а не своей копией в SQL."""
    from app.services.platform_query.students import responsible_student_ids, status_by_student

    sets: dict[str, list[str]] = {}
    for key in filters:
        if metric.dim(key).match == "responsible":
            found = await responsible_student_ids(ctx.db, [uuid.UUID(i) for i in ids.get(key, [])])
            if ctx.scope is not None:
                found &= set(ctx.scope)
            sets[key] = [str(i) for i in found]
    joins: dict[str, str] = {}
    needs_status = any(semantic.WORK_STATUS in metric.joins.get(j, "")
                       for k in list(filters) + list(group_by) for j in metric.dim(k).joins)
    if needs_status:
        statuses = await status_by_student(ctx.db, ctx.scope)
        joins["work_status"] = semantic.work_status_values(statuses)
    return {"student_sets": sets, "runtime_joins": joins}


async def _expand(ctx: ToolContext, metric: semantic.Metric, built: semantic.BuiltQuery, rows: list[dict], p,
                  ids: dict, filters: dict) -> dict:
    """Небольшое число про учеников — сразу и кто именно (до 10), чтобы ответ был развёрнутым, как у человека.
    Список считает сервер; модель только пересказывает."""
    if built.show != "number" or not rows:
        return {}
    try:
        n = int(float(rows[0].get("value") or 0))
    except (TypeError, ValueError):
        return {}
    if not 0 < n <= 10:
        return {}
    who: list[dict] = []
    if metric.key == "mentor_load" and ids.get("mentor"):
        from app.models.mentor_assignment import MentorAssignment
        from app.services.platform_query.team import active_member
        from app.models.student import Student
        from sqlalchemy import select

        from app.services.assistant.scope import apply_scope

        q = (select(Student, MentorAssignment.role).join(MentorAssignment, MentorAssignment.student_id == Student.id)
             .where(MentorAssignment.mentor_id.in_(ids["mentor"]), active_member(),
                    Student.is_archived == False))  # noqa: E712
        if p.filters.get("role"):
            q = q.where(MentorAssignment.role == p.filters["role"])
        q = apply_scope(q, Student.id, ctx.scope).order_by(Student.intake_year, Student.full_name).limit(10)
        for st, role in (await ctx.db.execute(q)).all():
            who.append(row(student=ctx.pseudo.student(st.id, st.full_name), intake_year=st.intake_year,
                           role=fmt.VALUE_LABELS.get(getattr(role, "value", role), getattr(role, "value", role))))
    elif metric.key == "students":
        lst = semantic.build_query(metric, group_by=[], filters=filters, period=p.period, date_from=p.date_from,
                                   date_to=p.date_to, show="list", top_n=10, resolved_ids=ids)
        _, lrows, *_ = await sql_tool.execute(lst.sql, user=ctx.user, grants=ctx.grants, scope=ctx.scope, max_rows=10)
        who = _model_rows(ctx, lst, lrows)
    if not who:
        return {}
    return {"кто_именно": who, "how_to_answer": f"После числа перечисли их списком ({len(who)}), с главным о каждом."}


FOREIGN_STAFF = ("Пользователь видит только своих учеников, поэтому учеников и задачи другого сотрудника посчитать не "
                 "может. Ответь прямо: «Вы видите только своих учеников — нагрузку <сотрудника> посмотреть нельзя, "
                 "спросите у руководителя». Не называй это нулём.")


def _model_rows(ctx: ToolContext, built: semantic.BuiltQuery, rows: list[dict]) -> list[dict]:
    """Строки для модели: имена → метки, остальное как есть (с вычисткой контактов)."""
    kinds = {d.key: d.match for d in built.metric.dimensions}
    enums = {d.key for d in built.metric.dimensions if d.values}
    out = []
    for r in rows:
        new = {}
        sid = r.get("student_id")
        for key, value in r.items():
            if key == "student_id":
                continue
            if isinstance(value, str) and key == "student":
                new[key] = ctx.pseudo.student(sid, value) if sid else ctx.pseudo.label_for("student", value)
            elif isinstance(value, str) and (kinds.get(key) == "person" or key in ("assignee", "mentor")):
                new[key] = ctx.pseudo.label_for("staff", value)
            elif isinstance(value, str) and kinds.get(key) == "student":
                new[key] = ctx.pseudo.label_for("student", value)
            elif isinstance(value, str) and key in enums:
                new[key] = fmt.VALUE_LABELS.get(value, value)  # «банк», а не «bank»: модель пишет как в таблице
            else:
                new[key] = ctx.pseudo.scrub_value(value)
        out.append(row(**new))
    return out


def _is_count(built: semantic.BuiltQuery) -> bool:
    return built.agg == "count" or not built.metric.money


_JUNK_HINT = re.compile(r"потом|&|/|\\|,|;|\bили\b|\?", re.IGNORECASE)


def is_junk(dim, value) -> bool:
    """Значение разреза, которое явно заполнено с ошибкой (для показа отдельной строкой «Ошибки в данных»).

    Страна — всё, что не каноническое название (синонимы уже сведены country_sql). Другие текстовые разрезы —
    одна буква/цифра или несколько значений в одном поле («Малайзия потом Италия», «Италия & Корея»).
    """
    if value in (None, "") or dim.values or dim.kind != "text" or dim.match not in ("eq", "ilike", "country_any"):
        return False
    text = str(value).strip()
    if dim.key in ("country", "roadmap_country"):
        if text in semantic.COUNTRY_ALIASES:
            return False
        low = text.lower()
        mixed = any(c.lower() in low for c in semantic.COUNTRY_ALIASES)  # «Бакл-италия», «Китай гонконг»
        return len(text) <= 2 or mixed or bool(_JUNK_HINT.search(text)) or bool(re.search(r"[A-Za-z]", text))
    return len(text) <= 1 or bool(_JUNK_HINT.search(text))


def _sorted_breakdown(rows: list[dict], dims: list) -> list[dict]:
    """«Не указано» (пустой разрез) — в конец, остальное как вернул запрос (по убыванию)."""
    def empty(r: dict) -> bool:
        return any(r.get(d.key) in (None, "") for d in dims)
    return [r for r in rows if not empty(r)] + [r for r in rows if empty(r)]


def build_display(built: semantic.BuiltQuery, rows: list[dict], total: int, truncated: bool,
                  overall: float | None = None, money_total: tuple[float, str] | None = None) -> str:
    """Число, разбивка или список для человека. overall — итог без разреза (для «Всего» и долей)."""
    metric = built.metric
    agg_title = metric.aggregates[built.agg][1]
    # Без подписи-«шапки»: условия подсчёта показывает блок «Как посчитано», число — сам текст ответа.
    head = ""
    if built.show == "number":
        return ""
    if not rows:
        return ""
    if built.show == "table":
        dims = [metric.dim(k) for k in built.group_by]
        rows = _sorted_breakdown(rows, dims)
        share = overall is not None and overall > 0 and _is_count(built) and len(dims) == 1
        headers = [d.title for d in dims] + [agg_title] + (["Доля"] if share else [])
        body = []
        junk: list[dict] = []
        if len(dims) == 1:
            junk = [r for r in rows if is_junk(dims[0], r.get(dims[0].key))]
            rows = [r for r in rows if r not in junk]
        for r in rows:
            # Год — без разделителя тысяч («2027», а не «2 027»).
            line = [str(r.get(d.key)) if d.kind == "year" and r.get(d.key) is not None else fmt.fmt_value(r.get(d.key))
                    for d in dims]
            value = r.get("value")
            if metric.money and built.agg != "count":
                line.append(fmt.money(value, r.get("currency")))
            else:
                line.append(fmt.fmt_number(value))
            if share:
                line.append(_pct(value, overall))
            body.append(line)
        if junk:
            n = sum(float(r.get("value") or 0) for r in junk)
            values = ", ".join(f"«{r.get(dims[0].key)}» ({fmt.fmt_number(r.get('value'))})" for r in junk)
            line = [f"⚠ Ошибки в данных: {values}", fmt.fmt_number(n)] + ([_pct(n, overall)] if share else [])
            # Перед «не указано», если оно последнее.
            pos = len(body) - (1 if rows and rows[-1].get(dims[0].key) in (None, "") else 0)
            body.insert(pos, line)
        if body and money_total and len(dims) == 1:
            body.append(["**Всего**", f"**{fmt.money(money_total[0], money_total[1])}**"])
        if body and overall is not None and _is_count(built):
            body.append([f"**Всего**"] + [""] * (len(dims) - 1) + [f"**{fmt.fmt_number(overall)}**"]
                        + (["100%"] if share else []))
        right = set(range(len(dims), len(headers)))
        out = fmt.join_blocks(head, fmt.table(headers, body, right=right))
    else:
        cols = [(c[1], c[2]) for c in metric.list_columns if c[2]]
        out = fmt.join_blocks(head, fmt.rows_table(rows, cols))
    if truncated and total > len(rows):
        out += "\n\n" + fmt.truncated_line(len(rows), total)
    return out


def _pct(value, overall) -> str:
    share = float(value or 0) * 100 / overall
    return "<1%" if 0 < share < 0.5 else f"{round(share)}%"


def explain_text(built: semantic.BuiltQuery) -> str:
    """«Как посчитано» простыми словами: что считали, за какой период, с какими условиями."""
    metric = built.metric
    title = metric.title if built.agg == metric.default_agg else f"{metric.title} — {metric.aggregates[built.agg][1].lower()}"
    parts = [title]
    if built.period_label:
        parts.append(built.period_label)
    parts += built.filters_text
    if built.group_by:
        parts.append("разбивка: " + ", ".join(metric.dim(k).title.lower() for k in built.group_by))
    defaults = {"archived": "без архивных"}
    for key in built.injected_defaults:
        parts.append(defaults.get(key, f"{metric.dim(key).title.lower()}: по умолчанию"))
    if built.show == "list":
        parts.append("список записей")
    return " · ".join(parts)


def _summary(ctx: ToolContext, built: semantic.BuiltQuery, rows: list[dict], overall: float | None,
             money_total: tuple[float, str] | None = None) -> dict | None:
    """Готовые выводы для модели, чтобы текст ответа совпадал с таблицей."""
    if built.show == "list" and rows and any("intake_year" in r for r in rows):
        # Модель плохо считает строки сама («четверо 2027…» при пяти) — даём готовую разбивку.
        by_year: dict = {}
        for r in rows:
            by_year[r.get("intake_year") or "не указан"] = by_year.get(r.get("intake_year") or "не указан", 0) + 1
        return {"строк": len(rows), "по_году_поступления": by_year}
    if built.show != "table" or len(built.group_by) != 1:
        return None
    key = built.group_by[0]
    dim0 = built.metric.dim(key)
    junk = [r for r in rows if is_junk(dim0, r.get(key))]
    known = [r for r in rows if r.get(key) not in (None, "") and r not in junk]
    unknown = sum(float(r.get("value") or 0) for r in rows if r.get(key) in (None, ""))
    dim = built.metric.dim(key)

    def label(v):
        if dim.match == "person":
            return ctx.pseudo.label_for("staff", v)
        if dim.match == "student":
            return ctx.pseudo.label_for("student", v)
        return ctx.pseudo.scrub_value(v)

    share = overall is not None and overall > 0 and _is_count(built)

    def item(r: dict) -> dict:
        d = {"значение": label(r.get(key)), "сколько": r.get("value")}
        if share:
            d["доля"] = _pct(r.get("value"), overall)  # «какой процент…» — ответ из этой доли, сам не считай
        return d

    out: dict = {"разрез": dim.title, "первые": [item(r) for r in known[:3]]}
    if 3 < len(known) <= 15:
        out["остальные"] = [item(r) for r in known[3:]]
    if overall is not None:
        out["всего"] = overall
        parts = sum(float(r.get("value") or 0) for r in rows)
        if _is_count(built) and parts > overall:
            out["пояснение"] = (f"сумма строк ({fmt.fmt_number(parts)}) больше итога «всего» ({fmt.fmt_number(overall)} — "
                                "это разные объекты, например ученики): один объект входит в несколько групп "
                                "(у ученика два ведущих ментора). Называй итог так же, как метрику, и скажи это одной фразой")
    if money_total:
        out["всего"] = fmt.money(money_total[0], money_total[1])
    if unknown:
        out["без значения (не указано)"] = unknown
    if junk:
        out["ошибки в данных"] = {"значения": [ctx.pseudo.scrub_value(r.get(key)) for r in junk],
                                  "сколько": sum(float(r.get("value") or 0) for r in junk),
                                  "что сказать": "это поля, заполненные с ошибкой, — их стоит поправить в карточках"}
    return out


@tool("query_metric", DESCRIPTION, QueryMetricParams, available=_metric_available, source="metric",
      status_text="Считаю…", schema_for=_schema)
async def query_metric(ctx: ToolContext, p: QueryMetricParams) -> ToolResult:
    metric = semantic.metrics().get(p.metric)
    if metric is None or not semantic.metric_allowed(metric, ctx.grants):
        allowed = ", ".join(m.key for m in semantic.allowed_metrics(ctx.grants))
        raise ToolError(f"Метрика «{p.metric}» недоступна. Доступны: {allowed}")
    filters = {k: (ctx.pseudo.restore(v) if isinstance(v, str) else v) for k, v in p.filters.items()}
    for key in list(filters) + list(p.group_by):
        metric.dim(key)  # понятная ошибка с допустимыми разрезами
    ids, labels = await _resolve_people(ctx, metric, filters)
    # Ментор (видит только своих учеников) спрашивает про другого сотрудника — честное «не видно», а не «0».
    if ctx.scope is not None and getattr(ctx.user.role, "value", ctx.user.role) == "mentor":
        others = [v for k, vs in ids.items() if metric.dim(k).match in ("person", "responsible")
                  for v in vs if v != str(ctx.user.id)]
        if others:
            raise ToolError(FOREIGN_STAFF)
    runtime = await _platform_inputs(ctx, metric, filters, p.group_by, ids)
    built = semantic.build_query(
        metric, agg=p.agg, group_by=p.group_by, filters=filters, period=p.period, date_from=p.date_from,
        date_to=p.date_to, show=p.show, top_n=(semantic.MAX_TOP_N if p.show == "table" and p.top_n == 20 else p.top_n),
        resolved_ids=ids, resolved_labels=labels, **runtime,
    )
    columns, rows, total, truncated, checked = await sql_tool.execute(
        built.sql, user=ctx.user, grants=ctx.grants, scope=ctx.scope, max_rows=semantic.MAX_TOP_N,
    )
    if built.show == "number":
        total, truncated = 1, False
        if rows and rows[0].get("value") is None and built.agg in ("sum", "count"):
            rows[0]["value"] = 0  # SUM по пустому набору — это 0, а не «нет данных»
    overall = None
    money_total: tuple[float, str] | None = None
    if built.show == "table" and built.group_by:
        # Итог без разреза отдельным запросом: ученик в двух группах считается один раз,
        # а строки за пределами top_n тоже входят во «Всего».
        whole = semantic.build_query(
            metric, agg=p.agg, group_by=[], filters=filters, period=p.period, date_from=p.date_from,
            date_to=p.date_to, show="number", top_n=1, resolved_ids=ids, resolved_labels=labels, **runtime,
        )
        _, whole_rows, _, _, _ = await sql_tool.execute(
            whole.sql, user=ctx.user, grants=ctx.grants, scope=ctx.scope, max_rows=1)
        value = whole_rows[0].get("value") if whole_rows else None
        overall = float(value) if value is not None and not (metric.money and built.agg != "count") else None
        if metric.money and built.agg == "sum" and value is not None and whole_rows:
            # Деньги — итог только в одной валюте (иначе складывать нельзя); модели — готовая сумма.
            currency = whole_rows[0].get("currency")
            if currency and "," not in str(currency):
                money_total = (float(value), currency)
    # Для модели — фильтры как она их передала (метки), без настоящих имён.
    note_parts = [built.period_label]
    if p.filters:
        note_parts.append("фильтры: " + ", ".join(f"{k}={v}" for k, v in p.filters.items()))
    if built.injected_defaults:
        note_parts.append("по умолчанию: " + ", ".join(
            f"{k}={metric.defaults[k]}" for k in built.injected_defaults))
    return ToolResult(
        rows=_model_rows(ctx, built, rows), total_rows=total, truncated=truncated, sql=checked,
        note="; ".join(p for p in note_parts if p),
        display=build_display(built, rows, total, truncated, overall, money_total),
        explain=explain_text(built),
        extra={"metric": metric.key, "shown_to_user": True,
               **({"итог": summ} if (summ := _summary(ctx, built, rows, overall, money_total)) else {}),
               **(await _expand(ctx, metric, built, rows, p, ids, filters)),
               # Пользователь видит не всех учеников: подсчёт только по его скоупу (важно, если спрашивают
               # про чужого сотрудника — «0» значит «среди ваших учеников», а не «у него нет»).
               **({"права": f"посчитано только по ученикам, доступным пользователю ({len(ctx.scope)}). Если фильтр "
                            "по другому сотруднику — его учеников целиком пользователь не видит: так и скажите, "
                            "а не «у него 0»"}
                  if ctx.scope is not None else {})},
    )
