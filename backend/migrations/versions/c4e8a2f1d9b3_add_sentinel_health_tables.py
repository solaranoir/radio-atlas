"""add sentinel health tables

Revision ID: c4e8a2f1d9b3
Revises: b8e3d1f5a7c2
Create Date: 2026-12-23 19:30:00.000000

Additive Sentinel health persistence tables (P2 ATLAS-103):
- sentinel_instruments
- sentinel_health_current
- sentinel_health_events
- sentinel_health_hourly
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c4e8a2f1d9b3"
down_revision: str | Sequence[str] | None = "b8e3d1f5a7c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema with strictly additive Sentinel health tables."""
    op.create_table(
        "sentinel_instruments",
        sa.Column("instrument_id", sa.String(length=120), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("default_stage", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("instrument_id"),
    )

    op.create_table(
        "sentinel_health_current",
        sa.Column("instrument_id", sa.String(length=120), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_observation_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("availability", sa.String(length=16), nullable=False),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("integrity", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Double(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "availability IN ('reachable', 'unavailable', 'unknown')",
            name="ck_sentinel_current_availability",
        ),
        sa.CheckConstraint(
            "freshness IN ('current', 'stale', 'unknown')",
            name="ck_sentinel_current_freshness",
        ),
        sa.CheckConstraint(
            "integrity IN ('valid', 'invalid', 'unknown')",
            name="ck_sentinel_current_integrity",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_sentinel_current_attempts"),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["sentinel_instruments.instrument_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("instrument_id", "stage"),
    )
    op.create_index(
        "ix_sentinel_current_source_stage",
        "sentinel_health_current",
        ["source", "stage"],
    )
    op.create_index(
        "ix_sentinel_current_checked_at",
        "sentinel_health_current",
        ["checked_at"],
    )

    op.create_table(
        "sentinel_health_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("event_key", sa.String(length=128), nullable=False),
        sa.Column("instrument_id", sa.String(length=120), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_observation_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("availability", sa.String(length=16), nullable=False),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("integrity", sa.String(length=16), nullable=False),
        sa.Column("previous_availability", sa.String(length=16), nullable=True),
        sa.Column("previous_freshness", sa.String(length=16), nullable=True),
        sa.Column("previous_integrity", sa.String(length=16), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("occurrences", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "availability IN ('reachable', 'unavailable', 'unknown')",
            name="ck_sentinel_events_availability",
        ),
        sa.CheckConstraint(
            "freshness IN ('current', 'stale', 'unknown')",
            name="ck_sentinel_events_freshness",
        ),
        sa.CheckConstraint(
            "integrity IN ('valid', 'invalid', 'unknown')",
            name="ck_sentinel_events_integrity",
        ),
        sa.CheckConstraint("occurrences >= 1", name="ck_sentinel_events_occurrences"),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["sentinel_instruments.instrument_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_key"),
    )
    op.create_index(
        "ix_sentinel_events_instrument_checked",
        "sentinel_health_events",
        ["instrument_id", "stage", "checked_at"],
    )
    op.create_index(
        "ix_sentinel_events_checked_at",
        "sentinel_health_events",
        ["checked_at"],
    )
    op.create_index(
        "ix_sentinel_events_last_seen_at",
        "sentinel_health_events",
        ["last_seen_at"],
    )

    op.create_table(
        "sentinel_health_hourly",
        sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("instrument_id", sa.String(length=120), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("checks_total", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("reachable_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("unavailable_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "unknown_availability_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "current_freshness_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "stale_freshness_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "valid_integrity_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "invalid_integrity_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("max_latency_ms", sa.Double(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.CheckConstraint("checks_total >= 0", name="ck_sentinel_hourly_checks_total"),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["sentinel_instruments.instrument_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("bucket_start", "instrument_id", "stage"),
    )
    op.create_index(
        "ix_sentinel_hourly_bucket_start",
        "sentinel_health_hourly",
        ["bucket_start"],
    )


def downgrade() -> None:
    """Downgrade schema by removing Sentinel health tables."""
    op.drop_index("ix_sentinel_hourly_bucket_start", table_name="sentinel_health_hourly")
    op.drop_table("sentinel_health_hourly")

    op.drop_index("ix_sentinel_events_last_seen_at", table_name="sentinel_health_events")
    op.drop_index("ix_sentinel_events_checked_at", table_name="sentinel_health_events")
    op.drop_index("ix_sentinel_events_instrument_checked", table_name="sentinel_health_events")
    op.drop_table("sentinel_health_events")

    op.drop_index("ix_sentinel_current_checked_at", table_name="sentinel_health_current")
    op.drop_index("ix_sentinel_current_source_stage", table_name="sentinel_health_current")
    op.drop_table("sentinel_health_current")

    op.drop_table("sentinel_instruments")
