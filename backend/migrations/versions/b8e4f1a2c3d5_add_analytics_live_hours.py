"""add analytics live hours

Revision ID: b8e4f1a2c3d5
Revises: a7d3c9e1f2b4
Create Date: 2026-12-04 18:00:00.000000

Marks hours whose rollups the worker counted from memory, so the hourly
raw-spot refresh skips them (issue #110).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8e4f1a2c3d5"
down_revision: str | Sequence[str] | None = "a7d3c9e1f2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "analytics_live_hours",
        sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observation_count", sa.BigInteger(), nullable=False),
        sa.Column("late_spot_count", sa.BigInteger(), nullable=False),
        sa.Column(
            "written_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("bucket_start"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("analytics_live_hours")
