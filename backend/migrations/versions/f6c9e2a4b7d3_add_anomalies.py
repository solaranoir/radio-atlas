"""add anomalies

Revision ID: f6c9e2a4b7d3
Revises: e5b8d1f3a6c2
Create Date: 2026-11-20 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f6c9e2a4b7d3"
down_revision: str | Sequence[str] | None = "e5b8d1f3a6c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "anomalies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bucket_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolution", sa.String(length=8), nullable=False),
        sa.Column("anomaly_type", sa.String(length=16), nullable=False),
        sa.Column("subtype", sa.String(length=16), nullable=True),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("score", sa.Double(), nullable=False),
        sa.Column("dimension_type", sa.String(length=16), nullable=False),
        sa.Column("dimension_key", sa.String(length=128), nullable=False),
        sa.Column("primary_metric", sa.String(length=64), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("robust_z", sa.Double(), nullable=True),
        sa.Column("detector_version", sa.String(length=64), nullable=False),
        sa.Column("baseline_version", sa.String(length=64), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "detector_version",
            "dimension_type",
            "dimension_key",
            "resolution",
            "bucket_start",
            name="uq_anomalies_event",
        ),
    )
    op.create_index("ix_anomalies_bucket_start", "anomalies", ["bucket_start"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_anomalies_bucket_start", table_name="anomalies")
    op.drop_table("anomalies")
