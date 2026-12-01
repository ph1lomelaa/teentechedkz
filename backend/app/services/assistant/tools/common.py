"""Общие помощники инструментов: ученик по ссылке, обрезка, даты."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.core.config import settings
from app.models.student import Student
from app.models.user import User
from app.services.assistant.registry import ToolContext, ToolError, ToolResult
from app.services.assistant.scope import apply_scope, in_scope

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def tz() -> ZoneInfo:
    return ZoneInfo(settings.COMPANY_TIMEZONE)


def today() -> date:
    return datetime.now(tz()).date()


def period_bounds(date_from: date | None, date_to: date | None, *, default_days: int = 7) -> tuple[datetime, datetime]:
    """Границы периода в часовом поясе компании, конец включительно."""
    end_day = date_to or today()
    start_day = date_from or (end_day - timedelta(days=default_days - 1))
    if start_day > end_day:
        start_day, end_day = end_day, start_day
    start = datetime.combine(start_day, time.min, tzinfo=tz())
    end = datetime.combine(end_day + timedelta(days=1), time.min, tzinfo=tz())
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def clamp_limit(limit: int | None) -> int:
    return max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))


def jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(tz()).isoformat(timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "value") and not isinstance(value, (str, int, float, bool)):
        return value.value
    return value


def row(**kwargs: Any) -> dict:
    return {k: jsonable(v) for k, v in kwargs.items() if v is not None and v != ""}


def result(rows: list[dict], total: int, *, note: str | None = None, sources: list[dict] | None = None) -> ToolResult:
    return ToolResult(rows=rows, total_rows=total, truncated=total > len(rows), note=note, sources=sources or [])


def clip(text: str | None, size: int) -> str | None:
    if text is None:
        return None
    text = text.strip()
    return text if len(text) <= size else text[: size - 1] + "…"


async def resolve_student(ctx: ToolContext, ref: str | None, *, required: bool = True) -> Student | None:
    """Ученик по UUID, метке S12 или имени (имя ищется только в скоупе)."""
    if not ref:
        if required:
            raise ToolError("Не указан ученик")
        return None
    student_id = ctx.pseudo.resolve_student_id(ref)
    if student_id:
        student = await ctx.db.get(Student, student_id)
        if not student or not in_scope(ctx.scope, student.id):
            raise ToolError("Ученик не найден или недоступен")
        return student
    name = ctx.pseudo.restore(str(ref)).strip()
    if len(name) < 2:
        raise ToolError("Слишком короткое имя для поиска ученика")
    query = select(Student).where(Student.full_name.ilike(f"%{name}%"))
    query = apply_scope(query, Student.id, ctx.scope).order_by(Student.is_archived, Student.full_name).limit(20)
    found = list((await ctx.db.execute(query)).scalars().all())
    if not found:
        # Падеж в вопросе: «с Оспановым», «у Нурлановой» — ищем по основам слов.
        stems = [min(_word_forms(w), key=len) for w in _words(name)]
        if stems:
            query = select(Student).where(*(Student.full_name.ilike(f"%{st}%") for st in stems))
            query = apply_scope(query, Student.id, ctx.scope).order_by(Student.is_archived, Student.full_name).limit(20)
            found = list((await ctx.db.execute(query)).scalars().all())
    if len(found) > 1:
        # «Оспанов» не должен совпадать с «Оспанова»: точное слово (с учётом падежа) важнее подстроки.
        exact = [st for st in found if _name_matches(name, st.full_name)]
        if exact:
            found = exact
    if not found:
        sim = func.similarity(Student.full_name, name)
        query = apply_scope(select(Student).where(sim > 0.3), Student.id, ctx.scope).order_by(sim.desc()).limit(6)
        found = list((await ctx.db.execute(query)).scalars().all())
    if not found:
        raise ToolError("Ученик с таким именем не найден среди доступных")
    if len(found) > 1:
        labels = ", ".join(f"{ctx.pseudo.student(s.id, s.full_name)} ({s.intake_year})" for s in found[:6])
        more = f" и ещё {len(found) - 6}" if len(found) > 6 else ""
        raise ToolError(f"Под имя подходят несколько учеников: {labels}{more}. Уточните, о ком речь (передайте метку).")
    return found[0]


_CASE_ENDINGS = ("ыми", "ами", "ями", "ым", "им", "ом", "ем", "ой", "ей", "ою", "ую", "ах",
                 "а", "я", "у", "ю", "е", "ы", "и")


def _words(text: str) -> list[str]:
    import re

    return [w for w in re.findall(r"[\w-]+", text.lower().replace("ё", "е")) if len(w) >= 2]


def _word_forms(word: str) -> set[str]:
    """Слово и его основа без падежного окончания (не короче 3 букв)."""
    forms = {word}
    for end in _CASE_ENDINGS:
        if word.endswith(end) and len(word) - len(end) >= 3:
            forms.add(word[: -len(end)])
    return forms


def _name_matches(query: str, full_name: str) -> bool:
    """Каждое слово запроса совпадает со словом ФИО целиком (с учётом падежа запроса)."""
    name_words = set(_words(full_name))
    # Женские формы ФИО в падежах: «Нурланова» → «Нурлановой», «Нурланову».
    for w in list(name_words):
        if w.endswith("а"):
            name_words |= {w[:-1] + e for e in ("ой", "ою", "у", "ы", "е")}
        elif w.endswith("я"):
            name_words |= {w[:-1] + e for e in ("ей", "ю", "и", "е")}
    return all(_word_forms(q) & name_words for q in _words(query))


def student_ref(ctx: ToolContext, student: Student | None = None, *, student_id: Any = None, name: str | None = None) -> str | None:
    if student is not None:
        return ctx.pseudo.student(student.id, student.full_name)
    if student_id is None:
        return None
    return ctx.pseudo.student(student_id, name)


def staff_ref(ctx: ToolContext, user: User | None = None, *, user_id: Any = None, name: str | None = None) -> str | None:
    if user is not None:
        return ctx.pseudo.staff(user.id, user.name)
    if user_id is None:
        return None
    return ctx.pseudo.staff(user_id, name)


async def staff_names(ctx: ToolContext, ids: set) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    rows = (await ctx.db.execute(select(User.id, User.name).where(User.id.in_(ids)))).all()
    return {r.id: r.name for r in rows}
