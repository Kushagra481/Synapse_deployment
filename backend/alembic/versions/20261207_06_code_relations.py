"""Static call and inheritance relations between indexed symbols."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261207_06"
down_revision = "20261207_05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "code_relations" not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            "code_relations",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "repository_id",
                sa.String(length=36),
                sa.ForeignKey("repositories.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("relation", sa.String(length=16), nullable=False),
            sa.Column("source_symbol_id", sa.String(length=36), nullable=False),
            sa.Column("source_file_path", sa.String(length=1024), nullable=False),
            sa.Column("target_name", sa.String(length=512), nullable=False),
            sa.Column("target_symbol_id", sa.String(length=36), nullable=True),
            sa.Column("target_file_path", sa.String(length=1024), nullable=True),
            sa.Column("start_line", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
    indexes = {i["name"] for i in sa.inspect(bind).get_indexes("code_relations")}
    wanted = {
        "ix_code_relations_repository_id": ["repository_id"],
        "ix_code_relations_source_symbol_id": ["source_symbol_id"],
        "ix_code_relations_target_symbol_id": ["target_symbol_id"],
        "ix_code_relations_repository_relation": ["repository_id", "relation"],
    }
    for name, columns in wanted.items():
        if name not in indexes:
            op.create_index(name, "code_relations", columns)


def downgrade() -> None:
    op.drop_table("code_relations")
