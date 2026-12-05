import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from app.analytics.aggregation import runtime
from app.analytics.aggregation.jobs import AggregationCounts
from app.analytics.aggregation.runtime import (
    run_aggregation_runtime,
    run_daily_job,
    run_hourly_job,
)


@pytest.mark.asyncio
async def test_hourly_job_runs_refresh_and_commits() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch("app.analytics.aggregation.runtime.run_hourly_incremental_refresh") as run_refresh,
    ):
        create_session.return_value.__enter__.return_value = session

        await run_hourly_job()

    run_refresh.assert_called_once()
    assert run_refresh.call_args.args[0] is session
    session.commit.assert_called_once_with()


@pytest.mark.asyncio
async def test_daily_job_runs_refresh_and_commits() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch("app.analytics.aggregation.runtime.run_daily_incremental_refresh") as run_refresh,
    ):
        create_session.return_value.__enter__.return_value = session

        await run_daily_job()

    run_refresh.assert_called_once()
    assert run_refresh.call_args.args[0] is session
    session.commit.assert_called_once_with()


@pytest.mark.asyncio
async def test_aggregation_runtime_starts_schedules() -> None:
    with patch(
        "app.analytics.aggregation.runtime.run_aggregation_schedules",
        new_callable=AsyncMock,
    ) as run_schedules:
        await run_aggregation_runtime()

    assert run_schedules.await_args is not None
    hourly, daily = run_schedules.await_args.args
    assert hourly.func is run_hourly_job
    assert hourly.args == (None,)
    assert daily is run_daily_job
    assert isinstance(run_schedules.await_args.kwargs["heavy_jobs"], asyncio.Lock)


@pytest.mark.asyncio
async def test_aggregation_runtime_uses_the_lock_it_is_given() -> None:
    heavy_jobs = asyncio.Lock()
    with patch(
        "app.analytics.aggregation.runtime.run_aggregation_schedules",
        new_callable=AsyncMock,
    ) as run_schedules:
        await run_aggregation_runtime(heavy_jobs=heavy_jobs)

    assert run_schedules.await_args is not None
    assert run_schedules.await_args.kwargs["heavy_jobs"] is heavy_jobs


@pytest.mark.asyncio
async def test_hourly_job_failure_is_logged_rolled_back_and_not_raised() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.run_hourly_incremental_refresh",
            side_effect=RuntimeError("number of parameters must be between 0 and 65535"),
        ),
        patch("app.analytics.aggregation.runtime.logger") as logger,
    ):
        create_session.return_value.__enter__.return_value = session

        await run_hourly_job()

    session.rollback.assert_called_once_with()
    session.commit.assert_not_called()
    logger.error.assert_called_once()
    extra = logger.error.call_args.kwargs["extra"]
    assert extra["job"] == "aggregation.hourly"
    assert extra["error_type"] == "RuntimeError"
    assert extra["retry_in_seconds"] == 3600


@pytest.mark.asyncio
async def test_hourly_job_logs_start_and_completion_with_counts() -> None:
    session = MagicMock(spec=Session)
    counts = AggregationCounts(buckets=2, band_rows=30, station_rows=900, spots_aggregated=1200)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.run_hourly_incremental_refresh",
            return_value=counts,
        ),
        patch("app.analytics.aggregation.runtime.logger") as logger,
    ):
        create_session.return_value.__enter__.return_value = session

        await run_hourly_job()

    started, completed = (call.kwargs["extra"] for call in logger.info.call_args_list)
    assert started["event"] == "job_started"
    assert completed["event"] == "job_completed"
    assert completed["run_id"] == started["run_id"]
    assert completed["job"] == "aggregation.hourly"
    assert completed | counts.as_log_fields() == completed
    assert completed["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_daily_job_failure_is_not_raised() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.run_daily_incremental_refresh",
            side_effect=RuntimeError("boom"),
        ),
    ):
        create_session.return_value.__enter__.return_value = session

        await run_daily_job()

    session.rollback.assert_called_once_with()


@pytest.mark.asyncio
async def test_slow_daily_run_completes_with_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(runtime.SLOW_RUN_SECONDS, "daily", -1)
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.run_daily_incremental_refresh",
            return_value=AggregationCounts(buckets=2),
        ),
        patch("app.analytics.aggregation.runtime.logger") as logger,
    ):
        create_session.return_value.__enter__.return_value = session

        await run_daily_job()

    session.commit.assert_called_once()
    completed = logger.warning.call_args.kwargs["extra"]
    assert completed["event"] == "job_completed"
    assert completed["job"] == "aggregation.daily"
    assert "slow-run threshold" in completed["warnings"][0]


@pytest.mark.asyncio
async def test_daily_run_under_threshold_completes_at_info() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.run_daily_incremental_refresh",
            return_value=AggregationCounts(buckets=2),
        ),
        patch("app.analytics.aggregation.runtime.logger") as logger,
    ):
        create_session.return_value.__enter__.return_value = session

        await run_daily_job()

    logger.warning.assert_not_called()
    assert runtime.SLOW_RUN_SECONDS["daily"] == 90 * 60
