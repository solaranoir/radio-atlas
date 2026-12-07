"""add review workflow

Revision ID: e7c4a9b2d1f6
Revises: d3a7b5c9e2f4
Create Date: 2026-12-07 02:00:00.000000

The human review queue for AI outputs (Phase 4 Story 7.3): items to
review, reviewers' scores and notes, visitors' flags, and a way to
withdraw a QSO Story that failed review.
"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e7c4a9b2d1f6"
down_revision: str | Sequence[str] | None = "d3a7b5c9e2f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now() -> sa.Column[datetime]:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.text("CURRENT_TIMESTAMP"),
        nullable=False,
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "review_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("output_kind", sa.String(length=20), nullable=False),
        sa.Column("output_ref", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("priority", sa.SmallInteger(), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rubric", sa.String(length=40), nullable=False),
        sa.Column("verdict", sa.String(length=20), nullable=True),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("outcome", sa.String(length=20), nullable=True),
        sa.Column("resolved_by", sa.String(length=100), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        _now(),
        sa.CheckConstraint("output_kind IN ('qso_story', 'forecast')", name="ck_review_kind"),
        sa.CheckConstraint("status IN ('open', 'resolved')", name="ck_review_status"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_review_items_one_open",
        "review_items",
        ["output_kind", "output_ref"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        "ix_review_items_queue",
        "review_items",
        ["priority", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_table(
        "review_annotations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("scores", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        _now(),
        sa.ForeignKeyConstraint(["item_id"], ["review_items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_review_annotations_item", "review_annotations", ["item_id"])
    op.create_table(
        "review_flags",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("visitor", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=20), nullable=False),
        sa.Column("comment", sa.String(length=500), nullable=True),
        _now(),
        sa.ForeignKeyConstraint(["item_id"], ["review_items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("item_id", "visitor", name="uq_review_flags_visitor"),
    )
    op.add_column(
        "qso_stories", sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("qso_stories", "withdrawn_at")
    op.drop_table("review_flags")
    op.drop_index("ix_review_annotations_item", table_name="review_annotations")
    op.drop_table("review_annotations")
    op.drop_index(
        "ix_review_items_queue",
        table_name="review_items",
        postgresql_where=sa.text("status = 'open'"),
    )
    op.drop_index(
        "ix_review_items_one_open",
        table_name="review_items",
        postgresql_where=sa.text("status = 'open'"),
    )
    op.drop_table("review_items")
