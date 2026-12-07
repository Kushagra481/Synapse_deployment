"""Background indexing jobs."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261207_05"
down_revision = "20261207_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "index_jobs" not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            "index_jobs",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "repository_id",
                sa.String(length=36),
                sa.ForeignKey("repositories.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("phase", sa.String(length=16), nullable=False),
            sa.Column("full_reindex", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("pull_remote", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("files_total", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("files_done", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("current_path", sa.String(length=1024), nullable=True),
            sa.Column("requested_by", sa.String(length=255), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("result", sa.JSON(), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
    indexes = {i["name"] for i in sa.inspect(bind).get_indexes("index_jobs")}
    for column in ("repository_id", "status"):
        name = f"ix_index_jobs_{column}"
        if name not in indexes:
            op.create_index(name, "index_jobs", [column])


def downgrade() -> None:
    op.drop_table("index_jobs")
