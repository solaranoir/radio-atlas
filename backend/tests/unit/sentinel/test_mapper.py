"""Unit tests for pure Sentinel stage event mappers (P2 ATLAS-102)."""

from datetime import UTC, datetime, timedelta

from sentinel import Availability, Freshness, Integrity, PipelineStage, ReasonCode

from app.domain import SolarObservation
from app.sentinel.mapper import (
    NOAA_FRESHNESS_POLICIES,
    PSK_INSTRUMENT_ID,
    ROLLUP_INSTRUMENT_ID,
    map_noaa_failure,
    map_noaa_observations,
    map_psk_commit,
    map_psk_normalization,
    map_psk_transport,
    map_rollup_heartbeat,
    map_storage_guard,
)

NOW = datetime(2026, 12, 23, 18, 0, 0, tzinfo=UTC)


def test_map_noaa_observations_uses_observation_time_not_aurora_forecast_time() -> None:
    obs = [
        SolarObservation(
            provider="noaa",
            observed_at=NOW - timedelta(minutes=5),
            observation_type="solar_wind",
            value=420.0,
            unit="km/s",
        ),
        SolarObservation(
            provider="noaa",
            observed_at=NOW - timedelta(hours=2),  # stale (> 5400s)
            observation_type="aurora",
            value=10.0,
            unit="cells",
            data={
                # Future forecast time must NEVER be used for freshness evaluation
                "forecast_at": (NOW + timedelta(minutes=30)).isoformat(),
                "cells": [],
            },
        ),
        SolarObservation(
            provider="noaa",
            observed_at=NOW - timedelta(hours=12),  # fresh for daily sunspot (< 48h)
            observation_type="sunspot_number",
            value=140.0,
            unit="count",
        ),
    ]

    mapped = {h.instrument_id: h for h in map_noaa_observations(obs, clock=lambda: NOW)}
    assert set(mapped) == set(NOAA_FRESHNESS_POLICIES)

    assert mapped["noaa:solar_wind"].availability is Availability.REACHABLE
    assert mapped["noaa:solar_wind"].freshness is Freshness.CURRENT
    assert mapped["noaa:solar_wind"].integrity is Integrity.VALID

    # Aurora used observed_at (2h old -> STALE), NOT forecast_at (+30m)
    assert mapped["noaa:aurora_forecast"].availability is Availability.REACHABLE
    assert mapped["noaa:aurora_forecast"].freshness is Freshness.STALE
    assert mapped["noaa:aurora_forecast"].last_observation_at == NOW - timedelta(hours=2)

    assert mapped["noaa:sunspot_number"].freshness is Freshness.CURRENT

    # Missing sub-feeds stay UNKNOWN rather than falsely CURRENT/VALID
    assert mapped["noaa:kp_index"].availability is Availability.REACHABLE
    assert mapped["noaa:kp_index"].freshness is Freshness.UNKNOWN
    assert mapped["noaa:kp_index"].integrity is Integrity.UNKNOWN


def test_map_noaa_failure_marks_all_subfeeds_unavailable() -> None:
    failed = map_noaa_failure(error=ConnectionError("swpc timeout"), clock=lambda: NOW)
    assert len(failed) == len(NOAA_FRESHNESS_POLICIES)
    for item in failed:
        assert item.availability is Availability.UNAVAILABLE
        assert item.freshness is Freshness.UNKNOWN
        assert item.integrity is Integrity.UNKNOWN
        assert item.error_code == ReasonCode.FEED_UNAVAILABLE.value
        assert "swpc timeout" in item.detail


def test_map_psk_transport_quiet_stream_keeps_transport_reachable() -> None:
    quiet = map_psk_transport(
        connected=True,
        last_observation_at=NOW - timedelta(minutes=12),
        quiet_stream=True,
        clock=lambda: NOW,
    )
    assert quiet.instrument_id == PSK_INSTRUMENT_ID
    assert quiet.stage == PipelineStage.TRANSPORT
    assert quiet.availability is Availability.REACHABLE
    assert quiet.freshness is Freshness.STALE
    assert ReasonCode.QUIET_STREAM.value in quiet.reasons

    disconnected = map_psk_transport(
        connected=False,
        error="MQTT EOF",
        clock=lambda: NOW,
    )
    assert disconnected.availability is Availability.UNAVAILABLE
    assert disconnected.error_code == ReasonCode.FEED_UNAVAILABLE.value


def test_map_psk_normalization_malformed_payload_is_invalid_while_reachable() -> None:
    invalid = map_psk_normalization(
        valid=False,
        last_observation_at=NOW - timedelta(seconds=10),
        rejected_count=3,
        detail="invalid JSON payload",
        clock=lambda: NOW,
    )
    assert invalid.stage == PipelineStage.NORMALIZATION
    assert invalid.availability is Availability.REACHABLE
    assert invalid.freshness is Freshness.CURRENT
    assert invalid.integrity is Integrity.INVALID
    assert invalid.error_code == ReasonCode.INVALID_PAYLOAD.value


def test_map_storage_guard_pause_and_recovery() -> None:
    paused = map_storage_guard(paused=True, database_gb=30.2, limit_gb=30.0, clock=lambda: NOW)
    assert paused.stage == PipelineStage.STORAGE_GUARD
    assert paused.availability is Availability.UNAVAILABLE
    assert paused.error_code == ReasonCode.STORAGE_GUARD_PAUSED.value
    assert "30.20 / 30.00 GB" in paused.detail

    resumed = map_storage_guard(paused=False, database_gb=12.4, limit_gb=30.0, clock=lambda: NOW)
    assert resumed.availability is Availability.REACHABLE
    assert resumed.error_code is None
    assert resumed.reasons == ()


def test_map_psk_commit_and_rollup_heartbeat() -> None:
    ok_commit = map_psk_commit(
        committed=True,
        last_observation_at=NOW - timedelta(seconds=2),
        batch_size=100,
        latency_ms=12.3,
        clock=lambda: NOW,
    )
    assert ok_commit.stage == PipelineStage.COMMIT
    assert ok_commit.availability is Availability.REACHABLE
    assert ok_commit.integrity is Integrity.VALID

    failed_commit = map_psk_commit(
        committed=False,
        error=RuntimeError("db connection lost"),
        clock=lambda: NOW,
    )
    assert failed_commit.availability is Availability.UNAVAILABLE
    assert failed_commit.error_code == ReasonCode.FEED_UNAVAILABLE.value

    ok_rollup = map_rollup_heartbeat(succeeded=True, job_name="live_hourly", clock=lambda: NOW)
    assert ok_rollup.instrument_id == ROLLUP_INSTRUMENT_ID
    assert ok_rollup.availability is Availability.REACHABLE

    failed_rollup = map_rollup_heartbeat(
        succeeded=False,
        job_name="daily_refresh",
        error="timeout",
        clock=lambda: NOW,
    )
    assert failed_rollup.availability is Availability.UNAVAILABLE
    assert "daily_refresh failed: timeout" in failed_rollup.detail
