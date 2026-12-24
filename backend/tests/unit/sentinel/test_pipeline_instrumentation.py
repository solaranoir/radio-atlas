"""Unit tests for ATLAS-101 pipeline instrumentation across NOAA, PSK, guard, and worker."""

import asyncio
import os
import signal
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sentinel import Availability, Freshness, InstrumentHealth, PipelineStage, ReasonCode

from app.ingestion.noaa import run_noaa_ingestion
from app.ingestion.psk_reporter import run_psk_reporter_ingestion
from app.ingestion.storage_guard import SpotStorageGuard
from app.ingestion.worker import run_worker
from app.providers.base import ProviderObservation
from app.sentinel.recorder import BoundedSentinelRecorder


class CapturingRecorder:
    def __init__(self) -> None:
        self.events: list[InstrumentHealth] = []

    def emit(
        self,
        health: InstrumentHealth,
        *,
        display_name: str | None = None,
    ) -> bool:
        del display_name
        self.events.append(health)
        return True


def _noaa_solar_wind_raw(observed_at: datetime) -> ProviderObservation:
    return ProviderObservation(
        provider="noaa",
        data={
            "observation_type": "solar_wind",
            "observed_at": observed_at.isoformat(),
            "proton_speed_kms": 450.0,
            "proton_density_cm3": 5.0,
            "proton_temperature_k": 100000.0,
        },
    )


def _psk_spot_raw(observed_at: datetime) -> ProviderObservation:
    return ProviderObservation(
        provider="psk_reporter",
        data={
            "sequence_number": 101,
            "sender_callsign": {"value": "K1ABC"},
            "receiver_callsign": {"value": "W2XYZ"},
            "sender_grid": {"value": "FN42"},
            "receiver_grid": {"value": "FN20"},
            "frequency": {"hz": 14074000},
            "band": {"value": "20m"},
            "mode": {"value": "FT8"},
            "snr_db": -8,
            "observed_at": observed_at.isoformat(),
            "transmitted_at": observed_at.isoformat(),
        },
    )


async def test_noaa_instrumentation_emits_subfeeds_without_duplicate_fetches() -> None:
    now = datetime.now(UTC)
    provider = MagicMock()
    provider.fetch = AsyncMock(return_value=[_noaa_solar_wind_raw(now - timedelta(minutes=2))])
    session = MagicMock()
    recorder = CapturingRecorder()

    with patch("app.ingestion.noaa.persist_observation") as persist:
        count = await run_noaa_ingestion(session, provider, sentinel_recorder=recorder)

    assert count == 1
    provider.fetch.assert_awaited_once()
    persist.assert_called_once()
    session.commit.assert_called_once()

    by_id = {e.instrument_id: e for e in recorder.events}
    assert len(by_id) == 6
    assert by_id["noaa:solar_wind"].availability is Availability.REACHABLE
    assert by_id["noaa:solar_wind"].freshness is Freshness.CURRENT
    assert by_id["noaa:kp_index"].freshness is Freshness.UNKNOWN


async def test_noaa_instrumentation_emits_failure_and_reraises() -> None:
    provider = MagicMock()
    provider.fetch = AsyncMock(side_effect=RuntimeError("NOAA 503"))
    session = MagicMock()
    recorder = CapturingRecorder()

    with pytest.raises(RuntimeError, match="NOAA 503"):
        await run_noaa_ingestion(session, provider, sentinel_recorder=recorder)

    assert len(recorder.events) == 6
    assert all(e.availability is Availability.UNAVAILABLE for e in recorder.events)
    assert all(e.error_code == ReasonCode.FEED_UNAVAILABLE.value for e in recorder.events)


async def test_psk_healthy_transport_with_storage_guard_pause_emits_independent_stages() -> None:
    now = datetime.now(UTC)
    raw = _psk_spot_raw(now - timedelta(seconds=5))

    async def fake_stream() -> AsyncGenerator[ProviderObservation, None]:
        yield raw

    provider = MagicMock()
    provider.stream.return_value = fake_stream()

    guard = SpotStorageGuard(limit_gb=30.0)
    session = MagicMock()
    session.execute.return_value.scalar_one.return_value = int(31.0 * 1024**3)
    recorder = CapturingRecorder()

    with patch("app.ingestion.psk_reporter.persist_spot_batch") as persist_batch:
        await run_psk_reporter_ingestion(
            session,
            provider,
            batch_size=1,
            flush_seconds=0.5,
            storage_guard=guard,
            sentinel_recorder=recorder,
        )

    persist_batch.assert_not_called()
    assert guard.paused is True
    assert guard.last_database_gb == 31.0
    assert guard.limit_gb == 30.0

    by_stage = {e.stage: e for e in recorder.events}
    assert by_stage[PipelineStage.TRANSPORT].availability is Availability.REACHABLE
    assert by_stage[PipelineStage.STORAGE_GUARD].availability is Availability.UNAVAILABLE
    assert by_stage[PipelineStage.STORAGE_GUARD].error_code == ReasonCode.STORAGE_GUARD_PAUSED.value


async def test_worker_starts_sentinel_recorder_only_when_flag_enabled() -> None:
    async def _forever(*_: object, **__: object) -> None:
        await asyncio.Event().wait()

    # Disabled (default): no sentinel_recorder kwarg passed
    disabled_settings = MagicMock(
        radio_atlas_spot_retention_days=0,
        radio_atlas_replay_session_ttl_seconds=3600,
        radio_atlas_live_rollups_enabled=False,
        radio_atlas_sentinel_collection_enabled=False,
    )
    ingestion_off = MagicMock(side_effect=_forever)
    aggregation_off = MagicMock(side_effect=_forever)
    with (
        patch("app.ingestion.worker.run_ingestion_runtime", ingestion_off),
        patch("app.ingestion.worker.run_aggregation_runtime", aggregation_off),
        patch("app.ingestion.worker.run_replay_cleanup_runtime", side_effect=_forever),
        patch("app.ingestion.worker.get_settings", return_value=disabled_settings),
    ):
        asyncio.get_running_loop().call_later(0.05, os.kill, os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(run_worker(), timeout=5)
    assert "sentinel_recorder" not in ingestion_off.call_args.kwargs
    assert "sentinel_recorder" not in aggregation_off.call_args.kwargs

    # Enabled: one shared BoundedSentinelRecorder wired into ingestion + aggregation
    enabled_settings = MagicMock(
        radio_atlas_spot_retention_days=0,
        radio_atlas_replay_session_ttl_seconds=3600,
        radio_atlas_live_rollups_enabled=False,
        radio_atlas_sentinel_collection_enabled=True,
    )
    ingestion_on = MagicMock(side_effect=_forever)
    aggregation_on = MagicMock(side_effect=_forever)
    with (
        patch("app.ingestion.worker.run_ingestion_runtime", ingestion_on),
        patch("app.ingestion.worker.run_aggregation_runtime", aggregation_on),
        patch("app.ingestion.worker.run_replay_cleanup_runtime", side_effect=_forever),
        patch("app.ingestion.worker.get_settings", return_value=enabled_settings),
    ):
        asyncio.get_running_loop().call_later(0.05, os.kill, os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(run_worker(), timeout=5)

    ing_rec = ingestion_on.call_args.kwargs["sentinel_recorder"]
    agg_rec = aggregation_on.call_args.kwargs["sentinel_recorder"]
    assert isinstance(ing_rec, BoundedSentinelRecorder)
    assert agg_rec is ing_rec
