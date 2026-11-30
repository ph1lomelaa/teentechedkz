"""ИИ-ассистент на дешёвой модели: оценки ответов, библиотека примеров, views, векторы.

План docs/PLAN_ASSISTANT_NANO_2026-11-30.md:
- assistant_messages.feedback — 👍/👎 автора диалога;
- assistant_examples — проверенные примеры «вопрос → вызов» с эмбеддингом (double precision[]);
- схема assistant пересоздаётся: в payment_schedule_items появилась колонка paid_amount;
- public.assistant_embeddings (pgvector) — только если расширение доступно, иначе NOTICE.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.core.bootstrap_db import assistant_schema_statements
from app.services.assistant import vector

revision = '150'
down_revision = '149'
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade():
    op.add_column('assistant_messages', sa.Column('feedback', postgresql.JSONB(), nullable=True))
    op.create_table(
        'assistant_examples',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('topic', sa.String(40), nullable=False),
        sa.Column('call', postgresql.JSONB(), nullable=False),
        sa.Column('embedding', postgresql.ARRAY(postgresql.DOUBLE_PRECISION()), nullable=True),
        sa.Column('embedding_model', sa.String(120), nullable=True),
        sa.Column('text_hash', sa.String(64), nullable=False),
        sa.Column('approved', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('source', sa.String(20), nullable=False, server_default='builtin'),
        sa.Column('source_message_id', _UUID, sa.ForeignKey('assistant_messages.id', ondelete='SET NULL'),
                  nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('text_hash', name='assistant_examples_text_hash_key'),
    )
    for stmt in assistant_schema_statements():
        op.execute(stmt)


def downgrade():
    for stmt in vector.DROP_STATEMENTS:
        op.execute(stmt)
    op.drop_table('assistant_examples')
    op.drop_column('assistant_messages', 'feedback')
