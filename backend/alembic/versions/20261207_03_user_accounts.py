"""Add database-backed accounts for opt-in self-service signup."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261207_03"
down_revision = "20261023_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "user_accounts" not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            "user_accounts",
            sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
            sa.Column("username", sa.String(length=64), nullable=False),
            sa.Column("password_hash", sa.String(length=255), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
            ),
        )
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("user_accounts")}
    if "ix_user_accounts_username" not in indexes:
        op.create_index("ix_user_accounts_username", "user_accounts", ["username"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_user_accounts_username", table_name="user_accounts")
    op.drop_table("user_accounts")
