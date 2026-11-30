"""Периоды для метрик: «за прошлую неделю» и т.п. считает код, а не модель.

Неделя — с понедельника, «сегодня» — в часовом поясе компании
(settings.COMPANY_TIMEZONE, tools.common.today). Конец периода включительно.
"""
from __future__ import annotations

from datetime import date, timedelta

from app.services.assistant.registry import ToolError

PRESETS = (
    "today", "yesterday", "this_week", "last_week", "last_7_days", "this_month", "last_month",
    "last_30_days", "this_quarter", "this_year", "last_year", "all_time", "custom",
)

MONTHS_GEN = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
              "октября", "ноября", "декабря")
MONTHS_NOM = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь",
              "октябрь", "ноябрь", "декабрь")


def _today() -> date:
    from app.services.assistant.tools import common

    return common.today()


def _month_end(d: date) -> date:
    nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return nxt - timedelta(days=1)


def label_ru(start: date | None, end: date | None) -> str:
    """«за 1–7 декабря 2026», «за ноябрь 2026», «за 2026 год», «за всё время»."""
    if start is None and end is None:
        return "за всё время"
    if start is None:
        return f"по {end.day} {MONTHS_GEN[end.month - 1]} {end.year}"
    if end is None:
        return f"с {start.day} {MONTHS_GEN[start.month - 1]} {start.year}"
    if start == end:
        return f"за {start.day} {MONTHS_GEN[start.month - 1]} {start.year}"
    if start.month == 1 and start.day == 1 and end.month == 12 and end.day == 31 and start.year == end.year:
        return f"за {start.year} год"
    if start.day == 1 and end == _month_end(start):
        return f"за {MONTHS_NOM[start.month - 1]} {start.year}"
    if start.year == end.year and start.month == end.month:
        return f"за {start.day}–{end.day} {MONTHS_GEN[start.month - 1]} {start.year}"
    if start.year == end.year:
        return f"за {start.day} {MONTHS_GEN[start.month - 1]} – {end.day} {MONTHS_GEN[end.month - 1]} {end.year}"
    return (f"за {start.day} {MONTHS_GEN[start.month - 1]} {start.year} – "
            f"{end.day} {MONTHS_GEN[end.month - 1]} {end.year}")


def resolve_period(preset: str | None, date_from: date | None = None,
                   date_to: date | None = None) -> tuple[date | None, date | None, str]:
    """(начало, конец включительно, подпись). Без периода — (None, None, 'за всё время')."""
    t = _today()
    if preset is None and (date_from or date_to):
        preset = "custom"
    if preset in (None, "all_time"):
        return None, None, label_ru(None, None)
    if preset == "custom":
        if not date_from and not date_to:
            raise ToolError("Для period=custom укажите date_from и/или date_to")
        start, end = date_from, date_to
        if start and end and start > end:
            start, end = end, start
        return start, end, label_ru(start, end)
    if preset == "today":
        start = end = t
    elif preset == "yesterday":
        start = end = t - timedelta(days=1)
    elif preset == "this_week":
        start, end = t - timedelta(days=t.weekday()), t
    elif preset == "last_week":
        end = t - timedelta(days=t.weekday() + 1)
        start = end - timedelta(days=6)
    elif preset == "last_7_days":
        start, end = t - timedelta(days=6), t
    elif preset == "this_month":
        start, end = t.replace(day=1), t
    elif preset == "last_month":
        end = t.replace(day=1) - timedelta(days=1)
        start = end.replace(day=1)
    elif preset == "last_30_days":
        start, end = t - timedelta(days=29), t
    elif preset == "this_quarter":
        start, end = date(t.year, 3 * ((t.month - 1) // 3) + 1, 1), t
    elif preset == "this_year":
        start, end = date(t.year, 1, 1), t
    elif preset == "last_year":
        start, end = date(t.year - 1, 1, 1), date(t.year - 1, 12, 31)
    else:
        raise ToolError(f"Неизвестный период {preset}. Допустимо: {', '.join(PRESETS)}")
    return start, end, label_ru(start, end)
