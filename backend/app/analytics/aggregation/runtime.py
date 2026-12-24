import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial

from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import (
    AggregationCounts,
    run_daily_incremental_refresh,
    run_hourly_incremental_refresh,
)
from app.analytics.aggregation.live import (
    LiveRollups,
    record_late_spots,
    write_hour,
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
from app.sentinel.mapper import map_rollup_heartbeat
from app.sentinel.recorder import SentinelRecorder

logger = get_logger(__name__)


_INTERVALS = {
    "hourly": HOURLY_AGGREGATION_INTERVAL_SECONDS,
    "daily": DAILY_AGGREGATION_INTERVAL_SECONDS,
}

# A completed run slower than this logs its completion at WARNING. The daily
# rollup re-reads a full day of spots: about 100 minutes for 12.7M spots on the
# production database's 0.1 CPU (Story 8.3 load tests), against a 2-hour target.
# Crossing 90 minutes means volume growth is eating the headroom; the fix then
# is building daily rollups from hourly ones (issue #128).
SLOW_RUN_SECONDS = {
    "daily": 90 * 60,
}


def _run_refresh(
    refresh: Callable[..., AggregationCounts],
    *,
    job_name: str,
) -> tuple[bool, float, str | None]:
    """Run one refresh in its own session; a failure is logged, never raised.

    Aggregation is idempotent and the next scheduled run re-covers the same
    lookback window, so a failed run must not take down the worker (which
    would also stop ingestion running beside it).
    """
    started = time.monotonic()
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
                limit = SLOW_RUN_SECONDS.get(job_name)
                elapsed = time.monotonic() - started
                if limit is not None and elapsed > limit:
                    run.warn(
                        f"took {elapsed / 60:.0f} min, over the {limit / 60:.0f} min "
                        "slow-run threshold; see issue #128"
                    )
            return True, round((time.monotonic() - started) * 1000.0, 2), None
        except Exception as exc:
            # job_run has logged the failure.
            session.rollback()
            return False, round((time.monotonic() - started) * 1000.0, 2), str(exc)


def _hourly(
    session: Session, *, now: datetime, live_rollups: LiveRollups | None = None
) -> AggregationCounts:
    return run_hourly_incremental_refresh(
        session,
        now=now,
        covered_live=live_rollups.covers if live_rollups is not None else None,
    )


def _daily(session: Session, *, now: datetime) -> AggregationCounts:
    if get_settings().radio_atlas_daily_from_hourly_enabled:
        return run_daily_incremental_refresh(session, now=now, from_hourly=True)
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


# How often the worker checks for closed hours to write from memory.
LIVE_FLUSH_INTERVAL_SECONDS = 60


def flush_live_rollups(live_rollups: LiveRollups, *, now: datetime | None = None) -> None:
    """Write closed hours counted in memory and record late spots (#110).

    Each hour commits on its own. A failed write puts the hour back for the
    next check; if the worker restarts first, the raw-spot fallback rolls it
    up. Failures are logged, never raised.
    """

    current = now or datetime.now(UTC)
    for hour in live_rollups.take_closed(now=current):
        with create_session() as session:
            try:
                with job_run(
                    logger,
                    "aggregation.live_hourly",
                    operation="aggregation",
                    retry_in_seconds=LIVE_FLUSH_INTERVAL_SECONDS,
                    bucket_start=hour.bucket_start.isoformat(),
                ) as run:
                    counts = write_hour(session, hour)
                    session.commit()
                    run.record(**counts.as_log_fields())
            except Exception:
                # job_run has logged the failure.
                session.rollback()
                live_rollups.restore(hour)
                continue
        live_rollups.mark_written(hour)

    reports = live_rollups.late_reports()
    if not reports:
        return
    with create_session() as session:
        try:
            for report in reports:
                record_late_spots(session, report)
                logger.warning(
                    "Late spots for an hour already rolled up from memory",
                    extra={
                        "operation": "aggregation",
                        "job": "aggregation.live_hourly",
                        "bucket_start": report.bucket_start.isoformat(),
                        "record_count": report.late_spot_count,
                        "fall_back": report.fall_back,
                    },
                )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "Recording late spots failed",
                extra={"operation": "aggregation", "job": "aggregation.live_hourly"},
            )


async def run_live_rollup_flushes(
    live_rollups: LiveRollups,
    *,
    interval_seconds: float = LIVE_FLUSH_INTERVAL_SECONDS,
    sentinel_recorder: SentinelRecorder | None = None,
) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        started = time.monotonic()
        # Blocking SQL; keep it off the event loop that serves MQTT intake.
        await asyncio.to_thread(flush_live_rollups, live_rollups)
        if sentinel_recorder is not None:
            sentinel_recorder.emit(
                map_rollup_heartbeat(
                    succeeded=True,
                    job_name="aggregation.live_hourly",
                    latency_ms=round((time.monotonic() - started) * 1000.0, 2),
                )
            )


async def run_hourly_job(
    live_rollups: LiveRollups | None = None,
    *,
    sentinel_recorder: SentinelRecorder | None = None,
) -> None:
    # Aggregation is blocking SQL that can run for minutes on busy hours; keep
    # it off the event loop so MQTT intake is not starved meanwhile.
    outcome = await asyncio.to_thread(
        _run_refresh, partial(_hourly, live_rollups=live_rollups), job_name="hourly"
    )
    if sentinel_recorder is not None and isinstance(outcome, tuple):
        succeeded, latency_ms, error = outcome
        sentinel_recorder.emit(
            map_rollup_heartbeat(
                succeeded=succeeded,
                job_name="aggregation.hourly",
                latency_ms=latency_ms,
                error=error,
            )
        )
    await asyncio.to_thread(run_station_top_backfill)
    if get_settings().radio_atlas_anomalies_enabled:
        await asyncio.to_thread(run_anomaly_scoring, "hour")


async def run_daily_job(*, sentinel_recorder: SentinelRecorder | None = None) -> None:
    outcome = await asyncio.to_thread(_run_refresh, _daily, job_name="daily")
    if sentinel_recorder is not None and isinstance(outcome, tuple):
        succeeded, latency_ms, error = outcome
        sentinel_recorder.emit(
            map_rollup_heartbeat(
                succeeded=succeeded,
                job_name="aggregation.daily",
                latency_ms=latency_ms,
                error=error,
            )
        )
    settings = get_settings()
    # Score yesterday before refreshing baselines: the stored set is then
    # still as of yesterday or earlier, so yesterday is never in its own cohort.
    if settings.radio_atlas_anomalies_enabled:
        await asyncio.to_thread(run_anomaly_scoring, "day")
    # Baselines read the daily rollups just refreshed.
    if settings.radio_atlas_baselines_enabled:
        await asyncio.to_thread(run_baseline_refresh)


async def run_aggregation_runtime(
    live_rollups: LiveRollups | None = None,
    *,
    heavy_jobs: asyncio.Lock | None = None,
    sentinel_recorder: SentinelRecorder | None = None,
) -> None:
    """Live flushes every minute; hourly and daily rollups at fixed times.

    ``heavy_jobs`` is shared with spot retention so database-heavy jobs never
    overlap (see ``scheduler``). The light live flush does not take it.
    """

    heavy_jobs = heavy_jobs or asyncio.Lock()
    async with asyncio.TaskGroup() as tasks:
        if live_rollups is not None:
            if sentinel_recorder is not None:
                tasks.create_task(
                    run_live_rollup_flushes(live_rollups, sentinel_recorder=sentinel_recorder)
                )
            else:
                tasks.create_task(run_live_rollup_flushes(live_rollups))
        hourly_job = (
            partial(run_hourly_job, live_rollups, sentinel_recorder=sentinel_recorder)
            if sentinel_recorder is not None
            else partial(run_hourly_job, live_rollups)
        )
        daily_job = (
            partial(run_daily_job, sentinel_recorder=sentinel_recorder)
            if sentinel_recorder is not None
            else run_daily_job
        )
        tasks.create_task(
            run_aggregation_schedules(
                hourly_job,
                daily_job,
                heavy_jobs=heavy_jobs,
            )
        )
