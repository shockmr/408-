"""add dify_accounts table

考研助手账号 ↔ Dify 账号的绑定表。

主键直接是 users.id（不是自增 id），从结构上保证「一个考研账号最多绑一个
Dify 账号」，写入天然幂等，符合"Dify 的账号数据以考研助手 userid 为主键"。

密码用 core/secretbox.py 加密后存，因为免密跳转需要拿明文去 Dify 换 Cookie，
不能用单向哈希。

Revision ID: 3f7c1d9ab204
Revises: 0a9d0b8b6211
Create Date: 2026-12-03 17:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '3f7c1d9ab204'
down_revision: str | None = '0a9d0b8b6211'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'dify_accounts',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('dify_email', sa.String(length=254), nullable=False),
        sa.Column('dify_password_enc', sa.String(length=512), nullable=False),
        sa.Column('dify_account_id', sa.String(length=64), nullable=True),
        sa.Column('dify_tenant_id', sa.String(length=64), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('last_login_at', sa.DateTime(), nullable=True),
        sa.Column('last_error', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_index(
        op.f('ix_dify_accounts_dify_email'), 'dify_accounts', ['dify_email'], unique=True
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_dify_accounts_dify_email'), table_name='dify_accounts')
    op.drop_table('dify_accounts')
