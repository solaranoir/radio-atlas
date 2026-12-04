import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import (
    AggregationCounts,
    run_daily_incremental_refresh,
    run_hourly_incremental_refresh,
)
from app.analytics.aggregation.scheduler import (
    DAILY_AGGREGATION_INTERVAL_SECONDS,
    HOURLY_AGGREGATION_INTERVAL_SECONDS,
    run_aggregation_schedules,
)
from app.analytics.aggregation.station_tops import (
    backfill_station_tops,
    missing_station_top_buckets,
)
from app.analytics.anomalies.runtime import run_anomaly_scoring, run_baseline_refresh
from app.config import get_settings
from app.infrastructure.database.session import create_session
from app.logging.jobs import job_run
from app.logging.logger import get_logger

logger = get_logger(__name__)


_INTERVALS = {
    "hourly": HOURLY_AGGREGATION_INTERVAL_SECONDS,
    "daily": DAILY_AGGREGATION_INTERVAL_SECONDS,
}


def _run_refresh(
    refresh: Callable[..., AggregationCounts],
    *,
    job_name: str,
) -> None:
    """Run one refresh in its own session; a failure is logged, never raised.

    Aggregation is idempotent and the next scheduled run re-covers the same
    lookback window, so a failed run must not take down the worker (which
    would also stop ingestion running beside it).
    """

    with create_session() as session:
        try:
            with job_run(
                logger,
                f"aggregation.{job_name}",
                operation="aggregation",
                retry_in_seconds=_INTERVALS[job_name],
            ) as run:
                counts = refresh(session, now=datetime.now(UTC))
                run.record(**counts.as_log_fields())
                session.commit()
        except Exception:
            # job_run has logged the failure.
            session.rollback()


def _hourly(session: Session, *, now: datetime) -> AggregationCounts:
    return run_hourly_incremental_refresh(session, now=now)


def _daily(session: Session, *, now: datetime) -> AggregationCounts:
    return run_daily_incremental_refresh(session, now=now)


# Leaderboards built per hourly run while backfilling existing rollups (#124).
# Each bucket sums one bucket's station rollups (tens of thousands of rows).
STATION_TOP_BACKFILL_HOURLY = 48
STATION_TOP_BACKFILL_DAILY = 7


def run_station_top_backfill() -> None:
    """Build missing station leaderboards; logs only when there is work.

    A failure is logged and left for the next hourly run.
    """

    with create_session() as session:
        try:
            pending = missing_station_top_buckets(session, resolution="day", limit=1)
            pending += missing_station_top_buckets(session, resolution="hour", limit=1)
        except Exception:
            logger.exception(
                "Station leaderboard backfill lookup failed",
                extra={"operation": "aggregation", "job": "aggregation.station_tops_backfill"},
            )
            return
        if not pending:
            return
        try:
            with job_run(
                logger,
                "aggregation.station_tops_backfill",
                operation="aggregation",
                retry_in_seconds=_INTERVALS["hourly"],
            ) as run:
                counts = backfill_station_tops(
                    session,
                    max_hourly=STATION_TOP_BACKFILL_HOURLY,
                    max_daily=STATION_TOP_BACKFILL_DAILY,
                )
                run.record(**counts)
        except Exception:
            # job_run has logged the failure.
            session.rollback()


async def run_hourly_job() -> None:
    # Aggregation is blocking SQL that can run for minutes on busy hours; keep
    # it off the event loop so MQTT intake is not starved meanwhile.
    await asyncio.to_thread(_run_refresh, _hourly, job_name="hourly")
    await asyncio.to_thread(run_station_top_backfill)
    if get_settings().radio_atlas_anomalies_enabled:
        await asyncio.to_thread(run_anomaly_scoring, "hour")


async def run_daily_job() -> None:
    await asyncio.to_thread(_run_refresh, _daily, job_name="daily")
    settings = get_settings()
    # Score yesterday before refreshing baselines: the stored set is then
    # still as of yesterday or earlier, so yesterday is never in its own cohort.
    if settings.radio_atlas_anomalies_enabled:
        await asyncio.to_thread(run_anomaly_scoring, "day")
    # Baselines read the daily rollups just refreshed.
    if settings.radio_atlas_baselines_enabled:
        await asyncio.to_thread(run_baseline_refresh)


async def run_aggregation_runtime() -> None:
    await run_aggregation_schedules(
        run_hourly_job,
        run_daily_job,
    )
