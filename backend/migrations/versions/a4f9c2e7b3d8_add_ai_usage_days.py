"""add ai usage days

Revision ID: a4f9c2e7b3d8
Revises: e7c4a9b2d1f6
Create Date: 2026-12-07 04:00:00.000000

AI requests, tokens and cost per UTC day, per feature and per endpoint
(Phase 4 Story 10.2). A handful of rows a day.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4f9c2e7b3d8"
down_revision: str | Sequence[str] | None = "e7c4a9b2d1f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "ai_usage_days",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('feature', 'endpoint')", name="ck_ai_usage_kind"),
        sa.PrimaryKeyConstraint("day", "kind", "name"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("ai_usage_days")
