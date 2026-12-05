import asyncio
import os
import signal
from unittest.mock import MagicMock, patch

import pytest

from app.analytics.aggregation.live import LiveRollups
from app.ingestion.worker import run_worker


async def _forever(*_: object, **__: object) -> None:
    await asyncio.Event().wait()


@pytest.mark.asyncio
@pytest.mark.parametrize(("retention_days", "expected"), [(14, True), (0, False)])
async def test_worker_starts_retention_only_when_enabled(
    retention_days: int, expected: bool
) -> None:
    settings = MagicMock(
        radio_atlas_spot_retention_days=retention_days,
        radio_atlas_replay_session_ttl_seconds=3600,
    )
    retention = MagicMock(side_effect=lambda days, heavy_jobs: _forever())
    cleanup = MagicMock(side_effect=lambda ttl: _forever())

    with (
        patch("app.ingestion.worker.run_ingestion_runtime", side_effect=_forever),
        patch("app.ingestion.worker.run_aggregation_runtime", side_effect=_forever),
        patch("app.ingestion.worker.run_retention_runtime", retention),
        patch("app.ingestion.worker.run_replay_cleanup_runtime", cleanup),
        patch("app.ingestion.worker.get_settings", return_value=settings),
    ):
        asyncio.get_running_loop().call_later(0.05, os.kill, os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(run_worker(), timeout=5)

    cleanup.assert_called_once_with(3600)
    assert retention.called is expected
    if expected:
        assert retention.call_args.args == (retention_days,)


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_worker_shares_live_rollups_between_ingestion_and_aggregation(
    enabled: bool,
) -> None:
    settings = MagicMock(
        radio_atlas_spot_retention_days=0,
        radio_atlas_replay_session_ttl_seconds=3600,
        radio_atlas_live_rollups_enabled=enabled,
    )
    ingestion = MagicMock(side_effect=_forever)
    aggregation = MagicMock(side_effect=_forever)

    with (
        patch("app.ingestion.worker.run_ingestion_runtime", ingestion),
        patch("app.ingestion.worker.run_aggregation_runtime", aggregation),
        patch("app.ingestion.worker.run_replay_cleanup_runtime", side_effect=_forever),
        patch("app.ingestion.worker.get_settings", return_value=settings),
    ):
        asyncio.get_running_loop().call_later(0.05, os.kill, os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(run_worker(), timeout=5)

    [live] = ingestion.call_args.args
    [aggregation_live] = aggregation.call_args.args
    assert aggregation_live is live
    assert isinstance(live, LiveRollups) is enabled
    if not enabled:
        assert live is None


@pytest.mark.asyncio
async def test_rollups_and_retention_share_one_heavy_jobs_lock() -> None:
    settings = MagicMock(
        radio_atlas_spot_retention_days=3,
        radio_atlas_replay_session_ttl_seconds=3600,
        radio_atlas_live_rollups_enabled=False,
    )
    aggregation = MagicMock(side_effect=_forever)
    retention = MagicMock(side_effect=_forever)

    with (
        patch("app.ingestion.worker.run_ingestion_runtime", side_effect=_forever),
        patch("app.ingestion.worker.run_aggregation_runtime", aggregation),
        patch("app.ingestion.worker.run_retention_runtime", retention),
        patch("app.ingestion.worker.run_replay_cleanup_runtime", side_effect=_forever),
        patch("app.ingestion.worker.get_settings", return_value=settings),
    ):
        asyncio.get_running_loop().call_later(0.05, os.kill, os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(run_worker(), timeout=5)

    lock = aggregation.call_args.kwargs["heavy_jobs"]
    assert isinstance(lock, asyncio.Lock)
    assert retention.call_args.kwargs["heavy_jobs"] is lock
