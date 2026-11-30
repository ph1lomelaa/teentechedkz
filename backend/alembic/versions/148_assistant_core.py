"""ИИ-ассистент: диалоги, аудит, действия, выгрузки, фоновые задачи, кеш сводок, расход.

Модели — app/models/assistant.py. Сам ассистент выключен флагом
AI_ASSISTANT_ENABLED; таблицы пустые, пока его не включат.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '148'
down_revision = '147'
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)
_JSONB = postgresql.JSONB
_TS = sa.DateTime(timezone=True)


def upgrade():
    op.create_table(
        'assistant_threads',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('channel', sa.String(20), nullable=False, server_default='web'),
        sa.Column('title', sa.String(200), nullable=False, server_default='Новый диалог'),
        sa.Column('created_at', _TS, nullable=True),
        sa.Column('updated_at', _TS, nullable=True),
    )
    op.create_index('ix_assistant_threads_user_id', 'assistant_threads', ['user_id'])
    op.create_index('ix_assistant_threads_user_updated', 'assistant_threads', ['user_id', 'updated_at'])

    op.create_table(
        'assistant_messages',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('thread_id', _UUID, sa.ForeignKey('assistant_threads.id', ondelete='CASCADE'), nullable=False),
        sa.Column('role', sa.String(20), nullable=False),
        sa.Column('content', sa.Text(), nullable=False, server_default=''),
        sa.Column('model_content', sa.Text(), nullable=True),
        sa.Column('tool_name', sa.String(80), nullable=True),
        sa.Column('tool_args', _JSONB, nullable=True),
        sa.Column('tool_result_meta', _JSONB, nullable=True),
        sa.Column('sql_text', sa.Text(), nullable=True),
        sa.Column('sources', _JSONB, nullable=True),
        sa.Column('pseudonym_map_encrypted', sa.Text(), nullable=True),
        sa.Column('model', sa.String(120), nullable=True),
        sa.Column('tokens_in', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('tokens_cached', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('tokens_out', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('cost_usd', sa.Float(), nullable=False, server_default='0'),
        sa.Column('created_at', _TS, nullable=True),
    )
    op.create_index('ix_assistant_messages_thread_id', 'assistant_messages', ['thread_id'])
    op.create_index('ix_assistant_messages_thread_created', 'assistant_messages', ['thread_id', 'created_at'])

    op.create_table(
        'assistant_actions',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('thread_id', _UUID, sa.ForeignKey('assistant_threads.id', ondelete='SET NULL'), nullable=True),
        sa.Column('message_id', _UUID, sa.ForeignKey('assistant_messages.id', ondelete='SET NULL'), nullable=True),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('action_type', sa.String(60), nullable=False),
        sa.Column('payload', _JSONB, nullable=False, server_default='{}'),
        sa.Column('preview', _JSONB, nullable=False, server_default='{}'),
        sa.Column('sources', _JSONB, nullable=False, server_default='[]'),
        sa.Column('status', sa.String(20), nullable=False, server_default='proposed'),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('result_ref', _JSONB, nullable=True),
        sa.Column('created_at', _TS, nullable=True),
        sa.Column('expires_at', _TS, nullable=False),
        sa.Column('confirmed_at', _TS, nullable=True),
        sa.Column('executed_at', _TS, nullable=True),
    )
    op.create_index('ix_assistant_actions_thread_id', 'assistant_actions', ['thread_id'])
    op.create_index('ix_assistant_actions_user_id', 'assistant_actions', ['user_id'])
    op.create_index('ix_assistant_actions_status', 'assistant_actions', ['status'])

    op.create_table(
        'assistant_exports',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('thread_id', _UUID, sa.ForeignKey('assistant_threads.id', ondelete='SET NULL'), nullable=True),
        sa.Column('source_message_id', _UUID, sa.ForeignKey('assistant_messages.id', ondelete='SET NULL'), nullable=True),
        sa.Column('sql_text', sa.Text(), nullable=False),
        sa.Column('file_format', sa.String(10), nullable=False, server_default='xlsx'),
        sa.Column('file_name', sa.String(200), nullable=False),
        sa.Column('storage_path', sa.String(1024), nullable=True),
        sa.Column('row_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('status', sa.String(20), nullable=False, server_default='ready'),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', _TS, nullable=True),
        sa.Column('expires_at', _TS, nullable=False),
        sa.Column('deleted_at', _TS, nullable=True),
    )
    op.create_index('ix_assistant_exports_user_id', 'assistant_exports', ['user_id'])
    op.create_index('ix_assistant_exports_status', 'assistant_exports', ['status'])
    op.create_index('ix_assistant_exports_expires_at', 'assistant_exports', ['expires_at'])

    op.create_table(
        'assistant_jobs',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('thread_id', _UUID, sa.ForeignKey('assistant_threads.id', ondelete='CASCADE'), nullable=True),
        sa.Column('kind', sa.String(40), nullable=False),
        sa.Column('params', _JSONB, nullable=False, server_default='{}'),
        sa.Column('status', sa.String(20), nullable=False, server_default='queued'),
        sa.Column('progress_done', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('progress_total', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('result_text', sa.Text(), nullable=True),
        sa.Column('result_meta', _JSONB, nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', _TS, nullable=True),
        sa.Column('finished_at', _TS, nullable=True),
    )
    op.create_index('ix_assistant_jobs_user_id', 'assistant_jobs', ['user_id'])
    op.create_index('ix_assistant_jobs_thread_id', 'assistant_jobs', ['thread_id'])

    op.create_table(
        'assistant_digests',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('source_type', sa.String(40), nullable=False),
        sa.Column('source_id', _UUID, nullable=False),
        sa.Column('period_from', _TS, nullable=False),
        sa.Column('period_to', _TS, nullable=False),
        sa.Column('last_item_id', sa.String(80), nullable=False),
        sa.Column('content_hash', sa.String(64), nullable=False),
        sa.Column('summary', sa.Text(), nullable=False),
        sa.Column('message_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('model', sa.String(120), nullable=True),
        sa.Column('created_at', _TS, nullable=True),
        sa.UniqueConstraint('source_type', 'source_id', 'period_from', 'period_to', 'last_item_id',
                            name='uq_assistant_digests_key'),
    )

    op.create_table(
        'assistant_usage',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('requests', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('exports', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('tokens_in', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('tokens_cached', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('tokens_out', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('cost_usd', sa.Float(), nullable=False, server_default='0'),
        sa.UniqueConstraint('user_id', 'day', name='uq_assistant_usage_user_day'),
    )
    op.create_index('ix_assistant_usage_day', 'assistant_usage', ['day'])


def downgrade():
    op.drop_table('assistant_usage')
    op.drop_table('assistant_digests')
    op.drop_table('assistant_jobs')
    op.drop_table('assistant_exports')
    op.drop_table('assistant_actions')
    op.drop_table('assistant_messages')
    op.drop_table('assistant_threads')
