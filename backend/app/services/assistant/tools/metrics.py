"""query_metric — подсчёты через семантический слой (semantic.py), без SQL от модели."""
from __future__ import annotations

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
        if dim.match not in ("person", "student"):
            continue
        values = raw if isinstance(raw, list) else [raw]
        found_ids, names = [], []
        for v in values:
            if dim.match == "person":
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


def _model_rows(ctx: ToolContext, built: semantic.BuiltQuery, rows: list[dict]) -> list[dict]:
    """Строки для модели: имена → метки, остальное как есть (с вычисткой контактов)."""
    kinds = {d.key: d.match for d in built.metric.dimensions}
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
            else:
                new[key] = ctx.pseudo.scrub_value(value)
        out.append(row(**new))
    return out


def build_display(built: semantic.BuiltQuery, rows: list[dict], total: int, truncated: bool) -> str:
    metric = built.metric
    agg_title = metric.aggregates[built.agg][1]
    head = fmt.caption([metric.title, built.period_label, *built.filters_text])
    if built.show == "number":
        value = rows[0].get("value") if rows else 0
        value = value if value is not None else 0
        shown = fmt.money(value, rows[0].get("currency") if rows else None) if metric.money and built.agg != "count" \
            else fmt.fmt_number(value)
        return fmt.join_blocks(f"**{agg_title}: {shown}**", head)
    if built.show == "table":
        dims = [metric.dim(k) for k in built.group_by]
        headers = [d.title for d in dims] + [agg_title]
        body = []
        for r in rows:
            line = [fmt.fmt_value(r.get(d.key)) for d in dims]
            value = r.get("value")
            if metric.money and built.agg != "count":
                line.append(fmt.money(value, r.get("currency")))
            else:
                line.append(fmt.fmt_number(value))
            body.append(line)
        out = fmt.join_blocks(head, fmt.table(headers, body, right={len(headers) - 1}) if body else "Ничего не найдено.")
    else:
        cols = [(c[1], c[2]) for c in metric.list_columns if c[2]]
        out = fmt.join_blocks(head, fmt.rows_table(rows, cols) if rows else "Ничего не найдено.")
    if truncated and total > len(rows):
        out += "\n\n" + fmt.truncated_line(len(rows), total)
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
    built = semantic.build_query(
        metric, agg=p.agg, group_by=p.group_by, filters=filters, period=p.period, date_from=p.date_from,
        date_to=p.date_to, show=p.show, top_n=p.top_n, resolved_ids=ids, resolved_labels=labels,
    )
    columns, rows, total, truncated, checked = await sql_tool.execute(
        built.sql, user=ctx.user, grants=ctx.grants, scope=ctx.scope, max_rows=semantic.MAX_TOP_N,
    )
    if built.show == "number":
        total, truncated = 1, False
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
        display=build_display(built, rows, total, truncated),
        extra={"metric": metric.key, "shown_to_user": True},
    )
