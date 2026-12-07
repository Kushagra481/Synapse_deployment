"""Diff snapshots and test runs for agent sessions."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261207_07"
down_revision = "20261207_06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "session_artifacts" not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            "session_artifacts",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("session_id", sa.String(length=36), sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("repository_id", sa.String(length=36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
    indexes = {i["name"] for i in sa.inspect(bind).get_indexes("session_artifacts")}
    for column in ("session_id", "repository_id"):
        if f"ix_session_artifacts_{column}" not in indexes:
            op.create_index(f"ix_session_artifacts_{column}", "session_artifacts", [column])


def downgrade() -> None:
    op.drop_table("session_artifacts")
