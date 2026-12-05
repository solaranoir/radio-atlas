import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from app.analytics.aggregation.scheduler import HOUR
from app.ingestion.retention import (
    RetentionResult,
    delete_spots_between,
    retention_cutoff,
    run_retention_job,
    run_retention_runtime,
    run_spot_retention,
)

NOW = datetime(2026, 11, 4, 17, 45, tzinfo=UTC)


def test_cutoff_is_start_of_day_retention_days_ago() -> None:
    assert retention_cutoff(NOW, 14) == datetime(2026, 10, 21, tzinfo=UTC)


def test_rejects_non_positive_arguments() -> None:
    session = MagicMock(spec=Session)

    with pytest.raises(ValueError):
        run_spot_retention(session, now=NOW, retention_days=0)
    with pytest.raises(ValueError):
        delete_spots_between(session, start_time=NOW, end_time=NOW, batch_size=0)


def test_job_logs_and_swallows_failures() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.ingestion.retention.create_session") as create_session,
        patch("app.ingestion.retention.run_spot_retention", side_effect=RuntimeError("boom")),
        patch("app.ingestion.retention.logger") as logger,
    ):
        create_session.return_value.__enter__.return_value = session

        run_retention_job(14)

    session.rollback.assert_called_once_with()
    logger.error.assert_called_once()


def test_job_logs_completion() -> None:
    result = RetentionResult(cutoff=NOW, days_processed=2, spots_deleted=10)

    with (
        patch("app.ingestion.retention.create_session"),
        patch("app.ingestion.retention.run_spot_retention", return_value=result) as run,
        patch("app.ingestion.retention.logger") as logger,
    ):
        run_retention_job(7)

    assert run.call_args.kwargs["retention_days"] == 7
    extra = logger.info.call_args.kwargs["extra"]
    assert extra["days_processed"] == 2
    assert extra["record_count"] == 10


@pytest.mark.asyncio
async def test_runtime_runs_at_forty_past_each_hour_under_the_shared_lock() -> None:
    heavy_jobs = asyncio.Lock()
    schedule = AsyncMock()

    with (
        patch("app.ingestion.retention.run_on_schedule", schedule),
        patch("app.ingestion.retention.run_retention_job") as job,
    ):
        await run_retention_runtime(14, heavy_jobs=heavy_jobs)
        assert schedule.await_args is not None
        run, kwargs = schedule.await_args.args[0], schedule.await_args.kwargs
        await run()

    assert kwargs == {"every": HOUR, "offset": timedelta(minutes=40), "heavy_jobs": heavy_jobs}
    job.assert_called_once_with(14)
