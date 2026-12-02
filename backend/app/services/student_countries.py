"""Основная страна ученика — одним правилом на все экраны.

Страна не хранится у самого ученика: она живёт в заявках (`Application`), и
основной считается та, у которой стоит `is_primary`, а если такой нет —
первая по порядку. Правило простое, но его читают и общая база, и доска
распределения, и разъехавшись они показали бы разную страну для одного
человека — в фильтре по стране это выглядит как потерянные ученики.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import String, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import Application


async def primary_country_by_student(
    db: AsyncSession, student_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """`{student_id: страна}` одним запросом вместо N+1 по ученикам."""
    if not student_ids:
        return {}

    result = await db.execute(
        select(Application.student_id, Application.country)
        .where(Application.student_id.in_(list(student_ids)))
        # `is_primary` вперёд, дальше стабильный порядок по id: без второго
        # ключа две заявки без признака основной меняли бы страну ученика
        # местами от запроса к запросу.
        .order_by(Application.is_primary.desc(), Application.id)
    )

    countries: dict[uuid.UUID, str] = {}
    for student_id, country in result.all():
        if country and student_id not in countries:
            countries[student_id] = country
    return countries


# Страна в заявках пишется вручную и вразнобой: на проде 02.12.2026 одна Корея была
# в 7 написаниях («Корея», «южная корея», «Южная Корея», «сеул»…). Для фильтров общей базы
# и разрезов ассистента приводим к одному названию; всё, что не узнали, — как есть, с заглавной.
COUNTRY_ALIASES: dict[str, tuple[str, ...]] = {
    "Корея": ("корея", "южная корея", "республика корея", "south korea", "korea", "republic of korea", "кр", "сеул"),
    "Китай": ("китай", "кнр", "china", "пекин", "шанхай", "beijing"),
    "Гонконг": ("гонконг", "hong kong", "hk"),
    "США": ("сша", "usa", "us", "америка", "united states"),
    "Великобритания": ("великобритания", "англия", "британия", "uk", "united kingdom", "england"),
    "ОАЭ": ("оаэ", "uae", "дубай", "эмираты"),
    "Италия": ("италия", "italy", "италия рим"),
    "Германия": ("германия", "germany"),
    "Япония": ("япония", "japan"),
    "Австрия": ("австрия", "austria"),
    "Венгрия": ("венгрия", "hungary"),
    "Чехия": ("чехия", "czech republic", "czechia"),
    "Малайзия": ("малайзия", "malaysia", "малазия"),
    "Канада": ("канада", "canada"),
    "Польша": ("польша", "poland"),
    "Франция": ("франция", "france"),
    "Нидерланды": ("нидерланды", "голландия", "netherlands"),
    "Испания": ("испания", "spain"),
    "Сингапур": ("сингапур", "singapore"),
    "Турция": ("турция", "turkey", "türkiye"),
    "Катар": ("катар", "qatar"),
    "Казахстан": ("казахстан", "kazakhstan"),
}


def country_sql(column: str) -> str:
    """Название страны в одном виде: синонимы → каноническое, остальное — с заглавной, без пробелов по краям."""
    norm = f"lower(btrim({column}))"
    whens = " ".join(f"WHEN {norm} IN ({', '.join(repr(a) for a in aliases)}) THEN {canon!r}"
                     for canon, aliases in COUNTRY_ALIASES.items())
    first_upper = f"upper(left(btrim({column}), 1)) || substr(btrim({column}), 2)"
    return f"(CASE WHEN COALESCE(btrim({column}), '') = '' THEN NULL {whens} ELSE {first_upper} END)"


def canonical_country(value: str) -> str:
    """«южная корея» → «Корея» (тот же словарь, что в country_sql)."""
    low = value.strip().lower()
    for canon, aliases in COUNTRY_ALIASES.items():
        if low in aliases:
            return canon
    text = value.strip()
    return text[:1].upper() + text[1:]  # как country_sql: «италия & корея» → «Италия & корея»


def is_known_country(value: str) -> bool:
    """Узнаваемая страна (а не «пока не определились», ссылка или «италия & корея»)."""
    return value in COUNTRY_ALIASES


def application_country_expr():
    """SQL-выражение «страна заявки в каноническом виде» — для фасетов и фильтра общей базы."""
    return literal_column(country_sql("applications.country"), String)
