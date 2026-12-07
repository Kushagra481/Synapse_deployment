"""Invitations, password resets and token revocation epochs."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261207_08"
down_revision = "20261207_07"
branch_labels = None
depends_on = None


def _timestamps():
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "invitations" not in existing:
        op.create_table(
            "invitations",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("code_hash", sa.String(length=64), nullable=False),
            sa.Column("created_by", sa.String(length=255), nullable=False),
            sa.Column("note", sa.String(length=255), nullable=True),
            sa.Column("max_uses", sa.Integer(), nullable=False),
            sa.Column("use_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_by", sa.String(length=255), nullable=True),
            *_timestamps(),
        )
        op.create_index("ix_invitations_code_hash", "invitations", ["code_hash"], unique=True)
    if "password_resets" not in existing:
        op.create_table(
            "password_resets",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("username", sa.String(length=64), nullable=False),
            sa.Column("code_hash", sa.String(length=64), nullable=False, unique=True),
            sa.Column("created_by", sa.String(length=255), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            *_timestamps(),
        )
        op.create_index("ix_password_resets_username", "password_resets", ["username"])
    if "token_epochs" not in existing:
        op.create_table(
            "token_epochs",
            sa.Column("username", sa.String(length=255), primary_key=True),
            sa.Column("not_before_ms", sa.BigInteger(), nullable=False),
            *_timestamps(),
        )


def downgrade() -> None:
    op.drop_table("token_epochs")
    op.drop_table("password_resets")
    op.drop_table("invitations")
