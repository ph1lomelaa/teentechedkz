"""ИИ-ассистент v2: память поправок («как правильно» из 👎, подтверждает админ).

Модель — app/models/assistant.py::AssistantMemory.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '152'
down_revision = '151'
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade():
    op.create_table(
        'assistant_memory',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('scope', sa.String(10), nullable=False, server_default='global'),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=True),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('question', sa.Text(), nullable=True),
        sa.Column('answer', sa.Text(), nullable=True),
        sa.Column('entity_refs', postgresql.JSONB(), nullable=False, server_default='[]'),
        sa.Column('source_message_id', _UUID, sa.ForeignKey('assistant_messages.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='proposed'),
        sa.Column('created_by', _UUID, sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('reviewed_by', _UUID, sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_assistant_memory_status', 'assistant_memory', ['status'])


def downgrade():
    op.drop_table('assistant_memory')
