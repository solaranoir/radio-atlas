"""add station top tables

Revision ID: a7d3c9e1f2b4
Revises: f6c9e2a4b7d3
Create Date: 2026-12-04 12:00:00.000000

The tables start empty; the worker's station top backfill fills them from the
existing station rollups, newest buckets first (issue #124).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7d3c9e1f2b4"
down_revision: str | Sequence[str] | None = "f6c9e2a4b7d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("analytics_station_top_hourly", "analytics_station_top_daily")


def upgrade() -> None:
    """Upgrade schema."""
    for table in TABLES:
        op.create_table(
            table,
            sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
            sa.Column("callsign", sa.String(length=32), nullable=False),
            sa.Column("observation_count", sa.BigInteger(), nullable=False),
            sa.PrimaryKeyConstraint("bucket_start", "callsign"),
        )


def downgrade() -> None:
    """Downgrade schema."""
    for table in reversed(TABLES):
        op.drop_table(table)
