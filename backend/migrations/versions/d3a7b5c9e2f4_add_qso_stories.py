"""add qso stories

Revision ID: d3a7b5c9e2f4
Revises: c9f2a6d4e8b1
Create Date: 2026-12-06 18:00:00.000000

Generated QSO Stories and the evidence bundles they were written from
(Phase 4 Story 4.2). Stories are kept permanently and served from here
instead of calling the model again (ADR-011).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d3a7b5c9e2f4"
down_revision: str | Sequence[str] | None = "c9f2a6d4e8b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "evidence_bundles",
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("bundle", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("fingerprint"),
    )
    op.create_table(
        "qso_stories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subject_key", sa.String(length=64), nullable=False),
        sa.Column("template", sa.String(length=80), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("bundle_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("settled", sa.Boolean(), nullable=False),
        sa.Column("story", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["bundle_fingerprint"], ["evidence_bundles.fingerprint"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_qso_stories_lookup",
        "qso_stories",
        ["subject_key", "template", "model", "created_at"],
        unique=False,
        postgresql_where=sa.text("settled"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        "ix_qso_stories_lookup", table_name="qso_stories", postgresql_where=sa.text("settled")
    )
    op.drop_table("qso_stories")
    op.drop_table("evidence_bundles")
