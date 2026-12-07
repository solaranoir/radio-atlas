"""add evaluation results

Revision ID: b8e3d1f5a7c2
Revises: a4f9c2e7b3d8
Create Date: 2026-12-07 18:00:00.000000

Automatic evaluations from the harness (Phase 4 Story 7.2). A row per
story, recorded output or forecast model per run: a few a day.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b8e3d1f5a7c2"
down_revision: str | Sequence[str] | None = "a4f9c2e7b3d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "evaluation_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("output_kind", sa.String(length=20), nullable=False),
        sa.Column("output_ref", sa.String(length=200), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("version", sa.String(length=120), nullable=False),
        sa.Column("rubric", sa.String(length=40), nullable=False),
        sa.Column("verdict", sa.String(length=20), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("scores", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("missing", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("output_kind IN ('qso_story', 'forecast')", name="ck_evaluation_kind"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_evaluation_results_version",
        "evaluation_results",
        ["output_kind", "version", "created_at"],
    )
    op.create_index(
        "ix_evaluation_results_ref", "evaluation_results", ["output_kind", "output_ref"]
    )
    op.create_index("ix_evaluation_results_run", "evaluation_results", ["run_id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_evaluation_results_run", table_name="evaluation_results")
    op.drop_index("ix_evaluation_results_ref", table_name="evaluation_results")
    op.drop_index("ix_evaluation_results_version", table_name="evaluation_results")
    op.drop_table("evaluation_results")
