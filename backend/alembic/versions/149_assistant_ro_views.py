"""ИИ-ассистент: роль tte_assistant_ro, схема assistant (views с фильтром видимости), индексы.

Решение — фильтр в теле каждого view, без RLS на базовых таблицах (план
30.11.2026, раздел «Права в БД»). Определения views и правила видимости —
app/services/assistant/views.py; тест полноты — tests/test_assistant_views.py.

Роль создаётся, только если у пользователя миграций есть CREATEROLE; иначе
NOTICE и бэкенд стартует как обычно (run_sql недоступен). Пароль роли —
ASSISTANT_DB_PASSWORD; пусто — роль NOLOGIN.
"""
from alembic import op

from app.core.bootstrap_db import assistant_schema_statements
from app.services.assistant import views

revision = '149'
down_revision = '148'
branch_labels = None
depends_on = None


def upgrade():
    for stmt in assistant_schema_statements():
        op.execute(stmt)


def downgrade():
    op.execute("DROP SCHEMA IF EXISTS assistant CASCADE")
    op.execute("DROP SCHEMA IF EXISTS assistant_internal CASCADE")
    for stmt in views.INDEX_STATEMENTS:
        name = stmt.split("EXISTS ", 1)[1].split(" ", 1)[0]
        op.execute(f"DROP INDEX IF EXISTS {name}")
    op.execute(f"""DO $r$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{views.RO_ROLE}') THEN
    EXECUTE 'DROP OWNED BY {views.RO_ROLE}';
    EXECUTE 'DROP ROLE {views.RO_ROLE}';
  END IF;
EXCEPTION WHEN insufficient_privilege THEN
  RAISE NOTICE 'assistant: нет прав удалить роль';
END $r$""")
