"""Track remote origins for repositories Synapse clones itself."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261207_04"
down_revision = "20261207_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "repository_remotes" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "repository_remotes",
        sa.Column(
            "repository_id",
            sa.String(length=36),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("remote_url", sa.String(length=1024), nullable=False),
        sa.Column("branch", sa.String(length=255), nullable=True),
        sa.Column("last_fetched_at", sa.String(length=64), nullable=True),
        sa.Column("last_commit_sha", sa.String(length=64), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("repository_remotes")
