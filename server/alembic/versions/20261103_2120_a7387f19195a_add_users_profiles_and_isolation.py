"""add users, sessions, profiles and per-user data isolation

Revision ID: a7387f19195a
Revises: bdcede20156d
Create Date: 2026-11-03 21:20:00.000000

账号体系（v1.3）。**手动编写，不是 autogenerate 的产物**：
autogenerate 在本项目上会漏表 —— 如果开发库里已经用 create_all 建过这些表，
Alembic 会把它们当成"已存在"从而只生成增量的一部分，那种脚本一上生产就崩。
所以这里逐张表显式写出来，并用合成旧库验证过 upgrade → downgrade → upgrade。

账号形态：纯用户名 + user_id 绑定，不再要求邮箱。

数据隔离的三处落点：
  1. documents.user_id         —— 每个账号一份快照
  2. attachment_blobs.owner_id —— 附件归属（原来 sha256 全局共享，是最大的越权口子）
  3. user_profiles.user_id     —— 个人信息一对一

旧数据的处理：documents 里 doc_key='default' 那一行的 user_id 保持 NULL，
谁都读不到，等用户在界面上显式认领（见 document_claims）。
迁移本身**绝不**把旧数据自动挂给某个账号 —— 第一个注册的人未必是数据的主人。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7387f19195a"
down_revision: str | Sequence[str] | None = "bdcede20156d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ---------------------------------------------------------------- users
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        # 邮箱账号时期的遗留列，保留可空以支持降级；新账号一律 NULL
        sa.Column("legacy_email", sa.String(length=254), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)
    op.create_index("ix_users_legacy_email", "users", ["legacy_email"], unique=True)

    # -------------------------------------------------------- user_sessions
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"], unique=False)
    op.create_index("ix_user_sessions_token_hash", "user_sessions", ["token_hash"], unique=True)
    op.create_index("ix_user_sessions_expires_at", "user_sessions", ["expires_at"], unique=False)

    # -------------------------------------------------------- user_profiles
    # 个人信息表：user_id 一对一，也是与账号的唯一连接。
    op.create_table(
        "user_profiles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("real_name", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("target_school", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("target_major", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("exam_year", sa.Integer(), nullable=True),
        sa.Column("target_score", sa.Integer(), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("bio", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_profiles_user_id", "user_profiles", ["user_id"], unique=True)

    # ----------------------------------------------------- attachment_blobs
    op.create_table(
        "attachment_blobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(length=200), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("filename", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("ext", sa.String(length=16), nullable=False, server_default="bin"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_attachment_blobs_storage_key", "attachment_blobs", ["storage_key"], unique=True)
    op.create_index("ix_attachment_blobs_owner_id", "attachment_blobs", ["owner_id"], unique=False)

    # ------------------------------------------------------ document_claims
    op.create_table(
        "document_claims",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("doc_key", sa.String(length=64), nullable=False),
        sa.Column("claimed_by", sa.Integer(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["claimed_by"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_document_claims_doc_key", "document_claims", ["doc_key"], unique=True)
    op.create_index("ix_document_claims_claimed_by", "document_claims", ["claimed_by"], unique=False)

    # ------------------------------------------- documents.user_id 归属列
    # SQLite 的 ADD COLUMN + 建索引必须走 batch（重建表），
    # 直接 op.add_column 在带外键时会失败。
    with op.batch_alter_table("documents") as batch:
        batch.add_column(sa.Column("user_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_documents_user_id_users", "users", ["user_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_documents_user_id", ["user_id"], unique=False)

    # 历史遗留的 'default' 行**不**在这里绑定任何账号，保持 user_id = NULL。
    # 它只能被显式认领（POST /auth/legacy/claim），这样谁都不会误拿别人的数据。


def downgrade() -> None:
    """降级回 v1.2（无账号状态）。

    **会丢掉账号与归属信息**（users/user_sessions/user_profiles/document_claims
    四张表整体删除，documents.user_id 列删除），但 documents.payload 与
    附件磁盘文件不受影响 —— 业务数据本身是可逆的，归属关系不是。
    需要在降级前先导出 users 表做备份。
    """
    with op.batch_alter_table("documents") as batch:
        batch.drop_index("ix_documents_user_id")
        batch.drop_constraint("fk_documents_user_id_users", type_="foreignkey")
        batch.drop_column("user_id")

    op.drop_index("ix_document_claims_claimed_by", table_name="document_claims")
    op.drop_index("ix_document_claims_doc_key", table_name="document_claims")
    op.drop_table("document_claims")

    op.drop_index("ix_attachment_blobs_owner_id", table_name="attachment_blobs")
    op.drop_index("ix_attachment_blobs_storage_key", table_name="attachment_blobs")
    op.drop_table("attachment_blobs")

    op.drop_index("ix_user_profiles_user_id", table_name="user_profiles")
    op.drop_table("user_profiles")

    op.drop_index("ix_user_sessions_expires_at", table_name="user_sessions")
    op.drop_index("ix_user_sessions_token_hash", table_name="user_sessions")
    op.drop_index("ix_user_sessions_user_id", table_name="user_sessions")
    op.drop_table("user_sessions")

    op.drop_index("ix_users_legacy_email", table_name="users")
    op.drop_index("ix_users_username", table_name="users")
    op.drop_table("users")