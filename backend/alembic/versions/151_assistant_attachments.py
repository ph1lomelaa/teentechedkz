"""ИИ-ассистент: вложения к вопросам (файлы и фото).

Модель — app/models/assistant.py::AssistantAttachment. Файлы — в MinIO
(assistant-uploads/<user>/...), скачивает только автор.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '151'
down_revision = '150'
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade():
    op.create_table(
        'assistant_attachments',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('thread_id', _UUID, sa.ForeignKey('assistant_threads.id', ondelete='CASCADE'), nullable=True),
        sa.Column('message_id', _UUID, sa.ForeignKey('assistant_messages.id', ondelete='CASCADE'), nullable=True),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('file_name', sa.String(255), nullable=False),
        sa.Column('mime_type', sa.String(120), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('storage_path', sa.String(1024), nullable=False),
        sa.Column('extracted_text', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_assistant_attachments_user_id', 'assistant_attachments', ['user_id'])
    op.create_index('ix_assistant_attachments_thread_id', 'assistant_attachments', ['thread_id'])
    op.create_index('ix_assistant_attachments_message_id', 'assistant_attachments', ['message_id'])


def downgrade():
    op.drop_table('assistant_attachments')
