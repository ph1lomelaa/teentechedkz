"""Дату оплаты остатка ставит финансист (решение 16.11.2026).

contracts.remaining_date_set_at — когда финансист поставил дату на платформе.
Пока её нет, «Остаток клиента (дата)» из Notion считается заглушкой (на проде
28.09.2026 у всех) и срока нет; после — это настоящий срок оплаты.
"""
from alembic import op
import sqlalchemy as sa

revision = '147'
down_revision = '146'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('contracts', sa.Column('remaining_date_set_at', sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column('contracts', 'remaining_date_set_at')
