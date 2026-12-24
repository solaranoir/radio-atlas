"""Unit tests for Sentinel repository helpers and configuration flags (ATLAS-103)."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sentinel import (
    Availability,
    Freshness,
    InstrumentHealth,
    Integrity,
    PipelineStage,
    ReasonCode,
)

from app.config import Settings
from app.sentinel.repository import build_event_key, floor_to_utc_hour, is_non_nominal


def test_sentinel_collection_flag_defaults_to_false() -> None:
    settings = Settings(radio_atlas_database_url="postgresql+psycopg://u:p@localhost:5432/db")
    assert settings.radio_atlas_sentinel_collection_enabled is False
    assert settings.radio_atlas_sentinel_event_retention_days == 30


def test_floor_to_utc_hour_normalizes_timezone() -> None:
    plus_two = timezone(timedelta(hours=2))
    ts = datetime(2026, 12, 23, 20, 42, 19, 123456, tzinfo=plus_two)
    floored = floor_to_utc_hour(ts)
    assert floored == datetime(2026, 12, 23, 18, 0, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="timezone-aware"):
        floor_to_utc_hour(datetime(2026, 12, 23, 18, 0, 0))


def test_build_event_key_is_deterministic_and_sensitive_to_state() -> None:
    now = datetime(2026, 12, 23, 18, 15, 0, tzinfo=UTC)
    a = InstrumentHealth(
        instrument_id="noaa:solar_wind",
        source="noaa_swpc",
        stage=PipelineStage.COMMIT,
        checked_at=now,
        availability=Availability.REACHABLE,
        freshness=Freshness.CURRENT,
        integrity=Integrity.VALID,
    )
    b = InstrumentHealth(
        instrument_id="noaa:solar_wind",
        source="noaa_swpc",
        stage=PipelineStage.COMMIT,
        checked_at=now,
        availability=Availability.REACHABLE,
        freshness=Freshness.CURRENT,
        integrity=Integrity.VALID,
    )
    c = InstrumentHealth(
        instrument_id="noaa:solar_wind",
        source="noaa_swpc",
        stage=PipelineStage.COMMIT,
        checked_at=now,
        availability=Availability.UNAVAILABLE,
        freshness=Freshness.UNKNOWN,
        integrity=Integrity.UNKNOWN,
        error_code=ReasonCode.FEED_UNAVAILABLE.value,
    )
    assert build_event_key(a) == build_event_key(b)
    assert len(build_event_key(a)) == 64
    assert build_event_key(a) != build_event_key(c)


def test_is_non_nominal_detects_outage_stale_invalid_and_error_code() -> None:
    now = datetime(2026, 12, 23, 18, 0, 0, tzinfo=UTC)
    healthy = InstrumentHealth(
        instrument_id="noaa:solar_wind",
        source="noaa_swpc",
        stage=PipelineStage.COMMIT,
        checked_at=now,
        availability=Availability.REACHABLE,
        freshness=Freshness.CURRENT,
        integrity=Integrity.VALID,
    )
    assert is_non_nominal(healthy) is False

    stale = InstrumentHealth(
        instrument_id="noaa:solar_wind",
        source="noaa_swpc",
        stage=PipelineStage.COMMIT,
        checked_at=now,
        availability=Availability.REACHABLE,
        freshness=Freshness.STALE,
        integrity=Integrity.VALID,
    )
    assert is_non_nominal(stale) is True

    guard_paused = InstrumentHealth(
        instrument_id="psk:mqtt_stream",
        source="psk_reporter",
        stage=PipelineStage.STORAGE_GUARD,
        checked_at=now,
        availability=Availability.UNAVAILABLE,
        freshness=Freshness.UNKNOWN,
        integrity=Integrity.UNKNOWN,
        error_code=ReasonCode.STORAGE_GUARD_PAUSED.value,
    )
    assert is_non_nominal(guard_paused) is True
