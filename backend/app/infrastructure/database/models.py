import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base

Index(
    "uq_spots_fallback_identity",
    "provider_id",
    "observed_at",
    "sender_callsign",
    "receiver_callsign",
    "frequency_hz",
    "mode",
    unique=True,
    postgresql_where=text("sequence_number IS NULL"),
    postgresql_nulls_not_distinct=True,
)


class Provider(Base):
    __tablename__ = "providers"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        unique=True,
    )
    display_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    provider_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    email: Mapped[str] = mapped_column(
        String(320),
        nullable=False,
        unique=True,
    )
    callsign: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class Station(Base):
    __tablename__ = "stations"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    callsign: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        unique=True,
    )
    grid_square: Mapped[str | None] = mapped_column(
        String(10),
        nullable=True,
    )
    latitude: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
    )
    longitude: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
    )
    entity_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    first_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class Spot(Base):
    __tablename__ = "spots"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    provider_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("providers.id"),
        nullable=False,
    )
    sequence_number: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    sender_station_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("stations.id"),
        nullable=True,
    )
    receiver_station_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("stations.id"),
        nullable=True,
    )
    sender_callsign: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    receiver_callsign: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    sender_grid: Mapped[str | None] = mapped_column(
        String(10),
        nullable=True,
    )
    receiver_grid: Mapped[str | None] = mapped_column(
        String(10),
        nullable=True,
    )
    frequency_hz: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    band: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
    )
    mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    snr_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    transmitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    sender_entity_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    receiver_entity_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        Index(
            "uq_spots_provider_sequence",
            "provider_id",
            "sequence_number",
            unique=True,
            postgresql_where=text("sequence_number IS NOT NULL"),
        ),
        Index(
            "uq_spots_fallback_identity",
            "provider_id",
            "observed_at",
            "sender_callsign",
            "receiver_callsign",
            "frequency_hz",
            "mode",
            unique=True,
            postgresql_where=text("sequence_number IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_spots_observed_at", "observed_at"),
        Index("ix_spots_band_observed_at", "band", "observed_at"),
    )


class SolarCondition(Base):
    __tablename__ = "solar_conditions"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    provider_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("providers.id"),
        nullable=False,
    )
    observation_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    value: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
    )
    unit: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint(
            "provider_id",
            "observation_type",
            "observed_at",
            name="uq_solar_conditions_provider_type_observed",
        ),
        Index(
            "ix_solar_conditions_observed_at",
            "observed_at",
        ),
        Index(
            "ix_solar_conditions_observation_type",
            "observation_type",
        ),
        Index(
            "ix_solar_conditions_type_observed_at",
            "observation_type",
            "observed_at",
        ),
    )


class AnalyticsBandHourly(Base):
    __tablename__ = "analytics_band_hourly"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    bucket_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    band: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    observation_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    unique_sender_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    unique_receiver_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    snr_sample_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    snr_min_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    snr_max_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    snr_avg_db: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint(
            "bucket_start",
            "band",
            "mode",
            name="uq_analytics_band_hourly_bucket_band_mode",
        ),
        Index(
            "ix_analytics_band_hourly_bucket_start",
            "bucket_start",
        ),
        Index(
            "ix_analytics_band_hourly_band_mode_bucket",
            "band",
            "mode",
            "bucket_start",
        ),
    )


class AnalyticsBandDaily(Base):
    __tablename__ = "analytics_band_daily"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    bucket_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    band: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    observation_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    unique_sender_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    unique_receiver_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    snr_sample_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    snr_min_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    snr_max_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    snr_avg_db: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint(
            "bucket_start",
            "band",
            "mode",
            name="uq_analytics_band_daily_bucket_band_mode",
        ),
        Index(
            "ix_analytics_band_daily_bucket_start",
            "bucket_start",
        ),
        Index(
            "ix_analytics_band_daily_band_mode_bucket",
            "band",
            "mode",
            "bucket_start",
        ),
    )


class AnalyticsStationHourly(Base):
    __tablename__ = "analytics_station_hourly"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    bucket_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    station_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("stations.id"),
        nullable=True,
    )
    callsign: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    direction: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )
    observation_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    unique_counterparty_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    snr_sample_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    snr_min_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    snr_max_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    snr_avg_db: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint(
            "bucket_start",
            "callsign",
            "direction",
            name="uq_analytics_station_hourly_bucket_callsign_direction",
        ),
        Index(
            "ix_analytics_station_hourly_bucket_start",
            "bucket_start",
        ),
        Index(
            "ix_analytics_station_hourly_callsign_direction_bucket",
            "callsign",
            "direction",
            "bucket_start",
        ),
        Index(
            "ix_analytics_station_hourly_station_id",
            "station_id",
        ),
    )


class AnalyticsStationDaily(Base):
    __tablename__ = "analytics_station_daily"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    bucket_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    station_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("stations.id"),
        nullable=True,
    )
    callsign: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    direction: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )
    observation_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    unique_counterparty_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    snr_sample_count: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    snr_min_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    snr_max_db: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    snr_avg_db: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint(
            "bucket_start",
            "callsign",
            "direction",
            name="uq_analytics_station_daily_bucket_callsign_direction",
        ),
        Index(
            "ix_analytics_station_daily_bucket_start",
            "bucket_start",
        ),
        Index(
            "ix_analytics_station_daily_callsign_direction_bucket",
            "callsign",
            "direction",
            "bucket_start",
        ),
        Index(
            "ix_analytics_station_daily_station_id",
            "station_id",
        ),
    )


class AnalyticsStationTopHourly(Base):
    """The busiest callsigns of one hour, sender plus receiver observations.

    Holds at most ``STATION_TOP_SIZE`` callsigns per bucket, so the station
    leaderboard sums a few hundred rows per bucket instead of every station
    rollup (Story 8.3 load tests, issue #124). Rebuilt with the hour's rollups.
    """

    __tablename__ = "analytics_station_top_hourly"

    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    callsign: Mapped[str] = mapped_column(String(32), primary_key=True)
    observation_count: Mapped[int] = mapped_column(BigInteger, nullable=False)


class AnalyticsStationTopDaily(Base):
    """The busiest callsigns of one UTC day; see ``AnalyticsStationTopHourly``."""

    __tablename__ = "analytics_station_top_daily"

    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    callsign: Mapped[str] = mapped_column(String(32), primary_key=True)
    observation_count: Mapped[int] = mapped_column(BigInteger, nullable=False)


class AnalyticsLiveHour(Base):
    """An hour whose rollups the worker counted from memory (issue #110).

    The hourly raw-spot refresh skips these hours. A row is removed when too
    many spots for the hour arrive after it was written, so the fallback
    rebuilds it from raw spots.
    """

    __tablename__ = "analytics_live_hours"

    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    observation_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Spots stored for the hour after it was written; not in its rollups.
    late_spot_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    written_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class AISpendDay(Base):
    """Model spend for one UTC day, for the daily budget (ADR-011, Phase 4 Story 2.3).

    Each attempt is charged its worst case before it is sent, and the
    difference is refunded once its real usage is known. A crash between the
    two leaves the worst case charged, which errs toward spending less.
    """

    __tablename__ = "ai_spend_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    spent_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False)
    refused_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class EvidenceBundleRecord(Base):
    """An evidence bundle a QSO Story was written from (Phase 4 Story 4.2).

    Stored once per fingerprint, so regenerations of one event share it.
    """

    __tablename__ = "evidence_bundles"

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    bundle: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class QSOStoryRecord(Base):
    """A generated QSO Story, kept permanently (ADR-011, Phase 4 Story 4.2).

    Looked up by event (``subject_key``), template version and model; the
    newest settled story is served instead of calling the model again.
    """

    __tablename__ = "qso_stories"
    __table_args__ = (
        Index(
            "ix_qso_stories_lookup",
            "subject_key",
            "template",
            "model",
            "created_at",
            postgresql_where=text("settled"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    subject_key: Mapped[str] = mapped_column(String(64), nullable=False)
    template: Mapped[str] = mapped_column(String(80), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    bundle_fingerprint: Mapped[str] = mapped_column(
        String(64), ForeignKey("evidence_bundles.fingerprint"), nullable=False
    )
    # Evidence built after the window's rollups were final: safe to reuse.
    settled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # The QSOStory without its evidence, which is in evidence_bundles.
    story: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    # Set when a reviewer withdraws the story (Story 7.3): never served again.
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIUsageDay(Base):
    """AI requests, tokens and cost per UTC day, per feature or endpoint (Story 10.2)."""

    __tablename__ = "ai_usage_days"
    __table_args__ = (CheckConstraint("kind IN ('feature', 'endpoint')", name="ck_ai_usage_kind"),)

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    requests: Mapped[int] = mapped_column(Integer, nullable=False)
    failures: Mapped[int] = mapped_column(Integer, nullable=False)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ReviewItemRecord(Base):
    """An AI output waiting for, or given, human review (Phase 4 Story 7.3)."""

    __tablename__ = "review_items"
    __table_args__ = (
        CheckConstraint("output_kind IN ('qso_story', 'forecast')", name="ck_review_kind"),
        CheckConstraint("status IN ('open', 'resolved')", name="ck_review_status"),
        Index(
            "ix_review_items_one_open",
            "output_kind",
            "output_ref",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index(
            "ix_review_items_queue",
            "priority",
            "created_at",
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    output_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # A story id, or for forecasts the model version reviewed.
    output_ref: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    # 0 is most urgent.
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    rubric: Mapped[str] = mapped_column(String(40), nullable=False)
    verdict: Mapped[str | None] = mapped_column(String(20), nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ReviewAnnotationRecord(Base):
    """Scores, comments, escalations and resolutions on a review item."""

    __tablename__ = "review_annotations"
    __table_args__ = (Index("ix_review_annotations_item", "item_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    item_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("review_items.id", ondelete="CASCADE"), nullable=False
    )
    reviewer: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    scores: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ReviewFlagRecord(Base):
    """A visitor's flag on a QSO Story: one per visitor per item."""

    __tablename__ = "review_flags"
    __table_args__ = (UniqueConstraint("item_id", "visitor", name="uq_review_flags_visitor"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    item_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("review_items.id", ondelete="CASCADE"), nullable=False
    )
    # The salted visitor hash (app/api/visitors.py), never an address.
    visitor: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    comment: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ReplaySessionRecord(Base):
    __tablename__ = "replay_sessions"

    session_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )
    start_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    end_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    position: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    state: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    speed: Mapped[float] = mapped_column(
        Double,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    __table_args__ = (Index("ix_replay_sessions_updated_at", "updated_at"),)


class SpotRetentionDay(Base):
    """A UTC day whose rollups were rebuilt before its raw spots were deleted.

    Written in the same transaction as the day's rollups so the retention job
    never re-aggregates a day whose raw spots are already partly deleted
    (which would overwrite rollups with lower counts).
    """

    __tablename__ = "spot_retention_days"

    day_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        primary_key=True,
    )
    rolled_up_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class AnomalyBaseline(Base):
    """Latest baseline snapshot per version, dimension, metric and seasonal slot.

    Only the current snapshot is kept: each refresh replaces the version's
    rows, so the table stays a few thousand band rows plus a capped number of
    station rows. Historical baselines are recomputed from rollups when
    needed, and anomaly events persist the evidence they were scored with.
    """

    __tablename__ = "anomaly_baselines"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    baseline_version: Mapped[str] = mapped_column(String(64), nullable=False)
    dimension_type: Mapped[str] = mapped_column(String(16), nullable=False)
    dimension_key: Mapped[str] = mapped_column(String(128), nullable=False)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    resolution: Mapped[str] = mapped_column(String(8), nullable=False)
    slot: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    method: Mapped[str] = mapped_column(String(40), nullable=False)
    quality: Mapped[str] = mapped_column(String(16), nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    transform: Mapped[str] = mapped_column(String(16), nullable=False)
    center: Mapped[float | None] = mapped_column(Double, nullable=True)
    scale: Mapped[float | None] = mapped_column(Double, nullable=True)
    mad: Mapped[float | None] = mapped_column(Double, nullable=True)
    expected_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    cohort_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cohort_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint(
            "baseline_version",
            "dimension_type",
            "dimension_key",
            "metric",
            "resolution",
            "slot",
            name="uq_anomaly_baselines_snapshot",
        ),
    )


class AnomalyEvent(Base):
    """A detected anomaly and the evidence snapshot that explains it (Story 5.3).

    ``id`` is a UUIDv5 of (detector_version, dimension, resolution, bucket), so
    rescoring the same window reproduces the same IDs. One event per
    dimension and bucket: if late data changes the primary metric, the event
    is replaced rather than duplicated.
    """

    __tablename__ = "anomalies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    bucket_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolution: Mapped[str] = mapped_column(String(8), nullable=False)
    anomaly_type: Mapped[str] = mapped_column(String(16), nullable=False)
    subtype: Mapped[str | None] = mapped_column(String(16), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    score: Mapped[float] = mapped_column(Double, nullable=False)
    dimension_type: Mapped[str] = mapped_column(String(16), nullable=False)
    dimension_key: Mapped[str] = mapped_column(String(128), nullable=False)
    primary_metric: Mapped[str] = mapped_column(String(64), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    robust_z: Mapped[float | None] = mapped_column(Double, nullable=True)
    detector_version: Mapped[str] = mapped_column(String(64), nullable=False)
    baseline_version: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint(
            "detector_version",
            "dimension_type",
            "dimension_key",
            "resolution",
            "bucket_start",
            name="uq_anomalies_event",
        ),
        Index("ix_anomalies_bucket_start", "bucket_start"),
    )


class EvaluationResultRecord(Base):
    """One output's automatic evaluation from a harness run (Phase 4 Story 7.2).

    A row per story, recorded output or forecast model per run: a few a
    day, so kept without a retention limit.
    """

    __tablename__ = "evaluation_results"
    __table_args__ = (
        CheckConstraint("output_kind IN ('qso_story', 'forecast')", name="ck_evaluation_kind"),
        Index("ix_evaluation_results_version", "output_kind", "version", "created_at"),
        Index("ix_evaluation_results_ref", "output_kind", "output_ref"),
        Index("ix_evaluation_results_run", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    output_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # A story id, a recording's id, or "model@version" for forecasts.
    output_ref: Mapped[str] = mapped_column(String(200), nullable=False)
    # What versions are matched on: a bundle fingerprint, or a model name.
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    # The prompt template or forecast model version.
    version: Mapped[str] = mapped_column(String(120), nullable=False)
    rubric: Mapped[str] = mapped_column(String(40), nullable=False)
    verdict: Mapped[str] = mapped_column(String(20), nullable=False)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Rubric CriterionScores, with scorer "code".
    scores: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    missing: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class SentinelInstrumentRecord(Base):
    """Stable registry of instruments observed by Sentinel (P2 ATLAS-103)."""

    __tablename__ = "sentinel_instruments"

    instrument_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    default_stage: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class SentinelHealthCurrentRecord(Base):
    """Latest persisted Sentinel health snapshot per (instrument_id, stage)."""

    __tablename__ = "sentinel_health_current"
    __table_args__ = (
        CheckConstraint(
            "availability IN ('reachable', 'unavailable', 'unknown')",
            name="ck_sentinel_current_availability",
        ),
        CheckConstraint(
            "freshness IN ('current', 'stale', 'unknown')",
            name="ck_sentinel_current_freshness",
        ),
        CheckConstraint(
            "integrity IN ('valid', 'invalid', 'unknown')",
            name="ck_sentinel_current_integrity",
        ),
        CheckConstraint("attempts >= 0", name="ck_sentinel_current_attempts"),
        Index("ix_sentinel_current_source_stage", "source", "stage"),
        Index("ix_sentinel_current_checked_at", "checked_at"),
    )

    instrument_id: Mapped[str] = mapped_column(
        String(120),
        ForeignKey("sentinel_instruments.instrument_id", ondelete="CASCADE"),
        primary_key=True,
    )
    stage: Mapped[str] = mapped_column(String(32), primary_key=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_observation_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    availability: Mapped[str] = mapped_column(String(16), nullable=False)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    integrity: Mapped[str] = mapped_column(String(16), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[float | None] = mapped_column(Double, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("''"))
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class SentinelHealthEventRecord(Base):
    """Meaningful Sentinel state transitions with coalescing for repeated failures."""

    __tablename__ = "sentinel_health_events"
    __table_args__ = (
        CheckConstraint(
            "availability IN ('reachable', 'unavailable', 'unknown')",
            name="ck_sentinel_events_availability",
        ),
        CheckConstraint(
            "freshness IN ('current', 'stale', 'unknown')",
            name="ck_sentinel_events_freshness",
        ),
        CheckConstraint(
            "integrity IN ('valid', 'invalid', 'unknown')",
            name="ck_sentinel_events_integrity",
        ),
        CheckConstraint("occurrences >= 1", name="ck_sentinel_events_occurrences"),
        Index(
            "ix_sentinel_events_instrument_checked",
            "instrument_id",
            "stage",
            "checked_at",
        ),
        Index("ix_sentinel_events_checked_at", "checked_at"),
        Index("ix_sentinel_events_last_seen_at", "last_seen_at"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
        autoincrement=True,
    )
    event_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    instrument_id: Mapped[str] = mapped_column(
        String(120),
        ForeignKey("sentinel_instruments.instrument_id", ondelete="CASCADE"),
        nullable=False,
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_observation_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    availability: Mapped[str] = mapped_column(String(16), nullable=False)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    integrity: Mapped[str] = mapped_column(String(16), nullable=False)
    previous_availability: Mapped[str | None] = mapped_column(String(16), nullable=True)
    previous_freshness: Mapped[str | None] = mapped_column(String(16), nullable=True)
    previous_integrity: Mapped[str | None] = mapped_column(String(16), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("''"))
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    occurrences: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class SentinelHealthHourlyRecord(Base):
    """Bounded hourly health aggregates per (bucket_start, instrument_id, stage)."""

    __tablename__ = "sentinel_health_hourly"
    __table_args__ = (
        CheckConstraint("checks_total >= 0", name="ck_sentinel_hourly_checks_total"),
        Index("ix_sentinel_hourly_bucket_start", "bucket_start"),
    )

    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(120),
        ForeignKey("sentinel_instruments.instrument_id", ondelete="CASCADE"),
        primary_key=True,
    )
    stage: Mapped[str] = mapped_column(String(32), primary_key=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    checks_total: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    reachable_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    unavailable_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    unknown_availability_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    current_freshness_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    stale_freshness_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    valid_integrity_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    invalid_integrity_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    max_latency_ms: Mapped[float | None] = mapped_column(Double, nullable=True)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
