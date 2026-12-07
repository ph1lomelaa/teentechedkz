"""MCP для Claude: OAuth 2.1 — клиенты (DCR), коды с PKCE, токены (хешами).

Модели — app/models/oauth.py. Включается флагом MCP_ENABLED (по умолчанию выключен).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '153'
down_revision = '152'
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade():
    op.create_table(
        'oauth_clients',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('client_id', sa.String(64), nullable=False),
        sa.Column('client_name', sa.String(200), nullable=False, server_default=''),
        sa.Column('redirect_uris', postgresql.JSONB(), nullable=False, server_default='[]'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_oauth_clients_client_id', 'oauth_clients', ['client_id'], unique=True)
    op.create_table(
        'oauth_codes',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('code_hash', sa.String(64), nullable=False),
        sa.Column('client_id', sa.String(64), nullable=False),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('redirect_uri', sa.String(2000), nullable=False),
        sa.Column('code_challenge', sa.String(200), nullable=False),
        sa.Column('scope', sa.String(200), nullable=False, server_default=''),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_oauth_codes_code_hash', 'oauth_codes', ['code_hash'], unique=True)
    op.create_table(
        'oauth_tokens',
        sa.Column('id', _UUID, primary_key=True),
        sa.Column('token_hash', sa.String(64), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('grant_id', _UUID, nullable=False),
        sa.Column('client_id', sa.String(64), nullable=False),
        sa.Column('user_id', _UUID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('scope', sa.String(200), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_oauth_tokens_token_hash', 'oauth_tokens', ['token_hash'], unique=True)
    op.create_index('ix_oauth_tokens_grant_id', 'oauth_tokens', ['grant_id'])
    op.create_index('ix_oauth_tokens_user_id', 'oauth_tokens', ['user_id'])


def downgrade():
    op.drop_table('oauth_tokens')
    op.drop_table('oauth_codes')
    op.drop_table('oauth_clients')
