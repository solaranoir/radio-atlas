"""PostgreSQL integration tests for SentinelHealthRepository (P2 ATLAS-103)."""

from datetime import UTC, datetime, timedelta

import pytest
from sentinel import (
    Availability,
    Freshness,
    InstrumentHealth,
    Integrity,
    PipelineStage,
    ReasonCode,
)
from sqlalchemy.orm import Session

from app.sentinel.repository import SentinelHealthRepository

pytestmark = pytest.mark.integration

BASE_TIME = datetime(2026, 12, 23, 18, 10, 0, tzinfo=UTC)


def _sample_health(
    *,
    instrument_id: str = "noaa:solar_wind",
    source: str = "noaa_swpc",
    stage: PipelineStage = PipelineStage.COMMIT,
    checked_at: datetime = BASE_TIME,
    availability: Availability = Availability.REACHABLE,
    freshness: Freshness = Freshness.CURRENT,
    integrity: Integrity = Integrity.VALID,
    latency_ms: float | None = 42.5,
    error_code: str | None = None,
    detail: str = "",
) -> InstrumentHealth:
    return InstrumentHealth(
        instrument_id=instrument_id,
        source=source,
        stage=stage,
        checked_at=checked_at,
        last_observation_at=checked_at - timedelta(seconds=30),
        last_success_at=checked_at if availability is Availability.REACHABLE else None,
        availability=availability,
        freshness=freshness,
        integrity=integrity,
        attempts=1,
        latency_ms=latency_ms,
        error_code=error_code,
        detail=detail,
        policy_version="2026.1",
        reasons=(error_code,) if error_code else (),
    )


def test_record_health_rejects_older_current_update_and_deduplicates_event_key(
    db_session: Session,
) -> None:
    repo = SentinelHealthRepository()
    newer = _sample_health(checked_at=BASE_TIME + timedelta(minutes=5), latency_ms=25.0)
    older = _sample_health(
        checked_at=BASE_TIME,
        availability=Availability.UNAVAILABLE,
        freshness=Freshness.UNKNOWN,
        integrity=Integrity.UNKNOWN,
        error_code=ReasonCode.FEED_UNAVAILABLE.value,
        latency_ms=100.0,
    )

    first = repo.record_health(db_session, newer, event_key="evt-newer-1")
    assert first.current_updated is True
    assert first.event_recorded is True
    assert first.duplicate_event is False

    # Replaying identical event_key is idempotent
    dup = repo.record_health(db_session, newer, event_key="evt-newer-1")
    assert dup.duplicate_event is True
    assert dup.current_updated is False
    assert dup.event_recorded is False

    # Out-of-order older snapshot must NOT overwrite newer current state
    out_of_order = repo.record_health(db_session, older, event_key="evt-older-1")
    assert out_of_order.current_updated is False
    assert out_of_order.event_recorded is False

    current = repo.list_current(db_session, source="noaa_swpc")
    assert len(current) == 1
    assert current[0].checked_at == newer.checked_at
    assert current[0].availability is Availability.REACHABLE


def test_record_health_coalesces_repeated_failures_and_tracks_transitions_and_hourly(
    db_session: Session,
) -> None:
    repo = SentinelHealthRepository()
    t0 = BASE_TIME
    t1 = BASE_TIME + timedelta(minutes=1)
    t2 = BASE_TIME + timedelta(minutes=2)
    t3 = BASE_TIME + timedelta(minutes=3)
    t4 = BASE_TIME + timedelta(minutes=4)

    # Initial healthy observation records baseline event
    o0 = repo.record_health(db_session, _sample_health(checked_at=t0, latency_ms=20.0))
    assert o0.event_recorded is True

    # Steady-state healthy repeat does not add redundant events
    o1 = repo.record_health(db_session, _sample_health(checked_at=t1, latency_ms=35.0))
    assert o1.current_updated is True
    assert o1.event_recorded is False
    assert o1.event_coalesced is False

    # Transition to storage_guard_paused inserts new transition event with previous_* captured
    paused_t2 = _sample_health(
        instrument_id="noaa:solar_wind",
        checked_at=t2,
        availability=Availability.UNAVAILABLE,
        freshness=Freshness.UNKNOWN,
        integrity=Integrity.UNKNOWN,
        error_code=ReasonCode.STORAGE_GUARD_PAUSED.value,
        detail="disk at 30 GB",
        latency_ms=10.0,
    )
    o2 = repo.record_health(db_session, paused_t2)
    assert o2.event_recorded is True
    assert o2.event_coalesced is False

    # Repeated identical failure coalesces instead of inserting unbounded rows
    paused_t3 = _sample_health(
        instrument_id="noaa:solar_wind",
        checked_at=t3,
        availability=Availability.UNAVAILABLE,
        freshness=Freshness.UNKNOWN,
        integrity=Integrity.UNKNOWN,
        error_code=ReasonCode.STORAGE_GUARD_PAUSED.value,
        detail="disk still at 30 GB",
        latency_ms=15.0,
    )
    o3 = repo.record_health(db_session, paused_t3)
    assert o3.event_recorded is False
    assert o3.event_coalesced is True

    # Recovery inserts a recovery transition event
    o4 = repo.record_health(db_session, _sample_health(checked_at=t4, latency_ms=50.0))
    assert o4.event_recorded is True

    events = repo.list_events(db_session, instrument_id="noaa:solar_wind")
    assert len(events) == 3  # initial healthy, coalesced pause, recovery
    recovery_evt, pause_evt, initial_evt = events
    assert recovery_evt.availability == Availability.REACHABLE.value
    assert recovery_evt.previous_availability == Availability.UNAVAILABLE.value
    assert pause_evt.occurrences == 2
    assert pause_evt.last_seen_at == t3
    assert pause_evt.previous_availability == Availability.REACHABLE.value
    assert initial_evt.previous_availability is None

    # Hourly aggregates capture all 5 checks and max latency
    hourly = repo.list_hourly(
        db_session,
        instrument_id="noaa:solar_wind",
        start=datetime(2026, 12, 23, 18, 0, 0, tzinfo=UTC),
        end=datetime(2026, 12, 23, 19, 0, 0, tzinfo=UTC),
    )
    assert len(hourly) == 1
    assert hourly[0].checks_total == 5
    assert hourly[0].reachable_count == 3
    assert hourly[0].unavailable_count == 2
    assert hourly[0].max_latency_ms == pytest.approx(50.0)
    assert hourly[0].last_checked_at == t4


def test_list_events_half_open_window_and_prune_events(db_session: Session) -> None:
    repo = SentinelHealthRepository()
    old_ts = BASE_TIME - timedelta(days=35)
    recent_ts = BASE_TIME

    repo.record_health(
        db_session,
        _sample_health(instrument_id="psk:mqtt_stream", source="psk_reporter", checked_at=old_ts),
    )
    repo.record_health(
        db_session,
        _sample_health(
            instrument_id="psk:mqtt_stream",
            source="psk_reporter",
            checked_at=recent_ts,
            availability=Availability.UNAVAILABLE,
            error_code=ReasonCode.FEED_UNAVAILABLE.value,
        ),
    )

    # Half-open [old_ts, recent_ts) includes old_ts and excludes recent_ts
    windowed = repo.list_events(
        db_session,
        instrument_id="psk:mqtt_stream",
        start=old_ts,
        end=recent_ts,
    )
    assert [e.checked_at for e in windowed] == [old_ts]

    deleted = repo.prune_events(db_session, older_than=BASE_TIME - timedelta(days=30))
    assert deleted == 1
    remaining = repo.list_events(db_session, instrument_id="psk:mqtt_stream")
    assert [e.checked_at for e in remaining] == [recent_ts]
