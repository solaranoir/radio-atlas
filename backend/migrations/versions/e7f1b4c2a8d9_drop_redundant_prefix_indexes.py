"""Drop five redundant leftmost-prefix B-tree indexes on rollup and solar tables.

Revision ID: e7f1b4c2a8d9
Revises: c4e8a2f1d9b3
Create Date: 2026-12-24 06:22:00.000000+00:00

Phase 5 Story 5.2 (#215). Each dropped single-column index is a strict leftmost
prefix of an existing unique or composite B-tree index on the same table, so
PostgreSQL already serves those predicates via the wider index while avoiding
redundant disk, shared_buffers, and write-IOPS overhead.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "e7f1b4c2a8d9"
down_revision: str | Sequence[str] | None = "c4e8a2f1d9b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REDUNDANT_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_solar_conditions_observation_type", "solar_conditions", ["observation_type"]),
    ("ix_analytics_band_hourly_bucket_start", "analytics_band_hourly", ["bucket_start"]),
    ("ix_analytics_band_daily_bucket_start", "analytics_band_daily", ["bucket_start"]),
    ("ix_analytics_station_hourly_bucket_start", "analytics_station_hourly", ["bucket_start"]),
    ("ix_analytics_station_daily_bucket_start", "analytics_station_daily", ["bucket_start"]),
)


def upgrade() -> None:
    for index_name, table_name, _columns in _REDUNDANT_INDEXES:
        op.drop_index(index_name, table_name=table_name, if_exists=True)


def downgrade() -> None:
    for index_name, table_name, columns in reversed(_REDUNDANT_INDEXES):
        op.create_index(index_name, table_name, columns, unique=False)
