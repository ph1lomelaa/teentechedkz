"""run_sql: универсальный SELECT по views схемы assistant.

Три барьера:
1. Валидатор (sqlglot): один SELECT/WITH, только views схемы assistant,
   без функций с побочными эффектами и чтения настроек; LIMIT ≤ 500.
2. Роль tte_assistant_ro: нет прав на public, транзакция только на чтение,
   statement_timeout 8 с.
3. Фильтры в теле views по сессии пользователя (токен живёт 1 минуту).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import sqlglot
from sqlglot import exp
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import settings
from app.models.user import User
from app.services.assistant.registry import ToolError
from app.services.assistant.views import VIEWS

MAX_ROWS = 500
VIEW_NAMES = frozenset(v.name for v in VIEWS)

# Функции, которые нельзя вызывать ни в каком виде.
_DENY_PREFIXES = ("pg_", "lo_", "dblink", "txid_", "set_config", "current_setting", "query_to_xml",
                  "table_to_xml", "cursor_to_xml", "nextval", "setval", "currval", "has_", "inet_",
                  "assistant_internal")
# Неизвестные sqlglot функции (exp.Anonymous) пропускаем только из этого списка.
_ANON_ALLOW = frozenset({
    "date_trunc", "date_part", "extract", "age", "now", "to_char", "to_date", "to_timestamp",
    "string_agg", "array_agg", "array_length", "cardinality", "unnest", "jsonb_array_elements",
    "jsonb_array_length", "jsonb_object_keys", "jsonb_extract_path_text", "json_agg", "jsonb_agg",
    "split_part", "initcap", "btrim", "ltrim", "rtrim", "regexp_replace", "position", "strpos",
    "left", "right", "lpad", "rpad", "replace", "translate", "abs", "ceil", "floor", "round",
    "trunc", "greatest", "least", "nullif", "coalesce", "count", "sum", "avg", "min", "max",
    "bool_or", "bool_and", "percentile_cont", "mode", "row_number", "rank", "dense_rank", "lag",
    "lead", "first_value", "last_value", "ntile", "generate_series", "make_date", "justify_interval",
    "similarity", "word_similarity", "concat_ws", "format", "md5", "length", "char_length",
    "date", "timezone", "isfinite", "filter",
})
_FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
    exp.Into, exp.Lock, exp.Copy, exp.Set, exp.Transaction, exp.Commit, exp.Rollback, exp.Grant,
    exp.TruncateTable, exp.Use, exp.Pragma,
)


class SqlRejected(ToolError):
    pass


def _func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this or "").lower()
    try:
        return node.sql_name().lower()
    except Exception:  # pragma: no cover
        return type(node).__name__.lower()


def validate_sql(sql: str, *, max_rows: int = MAX_ROWS) -> str:
    """Проверить и нормализовать запрос. Возвращает SQL с LIMIT ≤ max_rows."""
    raw = (sql or "").strip().rstrip(";").strip()
    if not raw:
        raise SqlRejected("Пустой запрос")
    try:
        statements = [s for s in sqlglot.parse(raw, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise SqlRejected(f"Не удалось разобрать SQL: {str(e)[:200]}") from e
    if len(statements) != 1:
        raise SqlRejected("Разрешён ровно один запрос")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise SqlRejected("Разрешён только SELECT")

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise SqlRejected(f"Запрещённая конструкция: {type(node).__name__}")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        name = (table.name or "").lower()
        schema = (table.db or "").lower()
        if table.catalog:
            raise SqlRejected("Обращение к другой базе запрещено")
        if not schema and name in cte_names:
            continue
        if isinstance(table.this, exp.Anonymous) or table.find(exp.Func):
            raise SqlRejected("Табличные функции запрещены")
        if schema not in ("", "assistant") or name not in VIEW_NAMES:
            raise SqlRejected(
                f"Таблица {schema + '.' if schema else ''}{name} недоступна. "
                "Доступны только views схемы assistant (см. describe_table)."
            )

    for func in tree.find_all(exp.Func):
        name = _func_name(func)
        if name.startswith(_DENY_PREFIXES):
            raise SqlRejected(f"Функция {name} запрещена")
        if isinstance(func, exp.Anonymous) and name not in _ANON_ALLOW:
            raise SqlRejected(f"Функция {name} не входит в список разрешённых")

    limit = tree.args.get("limit")
    current = None
    if limit is not None:
        try:
            current = int(limit.expression.name if hasattr(limit, "expression") and limit.expression else limit.name)
        except (TypeError, ValueError, AttributeError):
            current = None
    if current is None or current > max_rows:
        tree = tree.limit(max_rows, copy=False) if hasattr(tree, "limit") else tree
    return tree.sql(dialect="postgres")


def _limit_of(sql: str, default: int) -> int:
    """LIMIT запроса: если строк ровно столько — данных может быть больше, досчитываем COUNT."""
    try:
        limit = sqlglot.parse_one(sql, read="postgres").args.get("limit")
        return int(limit.expression.name) if limit is not None else default
    except Exception:
        return default


def strip_limit(sql: str) -> str:
    tree = sqlglot.parse_one(sql, read="postgres")
    tree.set("limit", None)
    tree.set("offset", None)
    return tree.sql(dialect="postgres")


# ---------------------------------------------------------------- выполнение
_ro_engine: AsyncEngine | None = None


def ro_engine() -> AsyncEngine:
    global _ro_engine
    if not settings.ASSISTANT_DATABASE_URL:
        raise ToolError("SQL-доступ ассистента не настроен (ASSISTANT_DATABASE_URL)")
    if _ro_engine is None:
        _ro_engine = create_async_engine(settings.ASSISTANT_DATABASE_URL, pool_size=3, max_overflow=2,
                                         pool_pre_ping=True)
    return _ro_engine


async def open_session(user: User, grants: frozenset[str], scope: list[uuid.UUID] | None) -> uuid.UUID:
    """Записать сессию под основной ролью (отдельная закоммиченная транзакция)."""
    from app.core.database import engine

    token = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM assistant_internal.sessions WHERE expires_at < now()"))
        await conn.execute(
            text(
                "INSERT INTO assistant_internal.sessions "
                "(token, user_id, role, perms, full_access, student_ids, telegram_content, expires_at) "
                "VALUES (:t, :u, :r, :p, :f, CAST(:s AS uuid[]), :tg, :e)"
            ),
            {
                "t": token, "u": user.id, "r": getattr(user.role, "value", str(user.role)),
                "p": sorted(grants), "f": scope is None, "s": [str(x) for x in (scope or [])],
                "tg": settings.AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED,
                "e": datetime.now(timezone.utc) + timedelta(minutes=1),
            },
        )
    return token


async def close_session(token: uuid.UUID) -> None:
    from app.core.database import engine

    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM assistant_internal.sessions WHERE token = :t"), {"t": token})


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


async def execute(
    sql: str, *, user: User, grants: frozenset[str], scope: list[uuid.UUID] | None,
    max_rows: int = MAX_ROWS, count_total: bool = True,
) -> tuple[list[str], list[dict], int, bool, str]:
    """Выполнить проверенный SELECT. Возвращает (колонки, строки, total, truncated, sql)."""
    checked = validate_sql(sql, max_rows=max_rows)
    token = await open_session(user, grants, scope)
    try:
        async with ro_engine().connect() as conn:
            async with conn.begin():
                await conn.execute(text("SELECT set_config('assistant.session', :t, true)"), {"t": str(token)})
                try:
                    result = await conn.exec_driver_sql(checked)
                except Exception as e:  # ошибки SQL отдаём модели, чтобы она исправила запрос
                    raise ToolError(f"Ошибка SQL: {_short_error(e)}") from e
                columns = list(result.keys())
                rows = [dict(zip(columns, (_jsonable(v) for v in r))) for r in result.fetchall()]
                total, truncated = len(rows), False
                if count_total and rows and len(rows) >= _limit_of(checked, max_rows):
                    try:
                        cnt = await conn.exec_driver_sql(f"SELECT count(*) FROM ({strip_limit(checked)}) AS q")
                        total = int(cnt.scalar() or 0)
                    except Exception:
                        total = len(rows)
                    truncated = total > len(rows)
    finally:
        await close_session(token)
    return columns, rows, total, truncated, checked


def _short_error(e: Exception) -> str:
    msg = str(getattr(e, "orig", None) or e)
    return msg.split("\n[SQL", 1)[0][:300]
