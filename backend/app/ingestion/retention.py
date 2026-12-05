"""Raw spot retention: roll up, then delete spots older than the retention window.

Raw spots dominate storage (~270 bytes each including indexes) and arrive at
tens to hundreds per second, so they cannot be kept indefinitely. Analytics,
the timeline and anomaly detection read hourly/daily rollups, which are tiny
and kept forever. Replay of raw spots is limited to the retention window.

Each expired UTC day is processed oldest-first as a self-contained unit:

1. Roll up each hour of the day that has no hourly rollup yet, one hour per
   transaction. This repairs hours an earlier aggregation run missed (for
   example during a crash) before their source data is gone. Hours the
   hourly refresh already rolled up are not recomputed.
2. Rebuild the day's daily rollup and record the day in
   ``spot_retention_days``, in one transaction.
3. Delete the day's spots in bounded batches, committing each batch to keep
   transactions, locks and WAL bursts small.

Committing each hour separately matters on a small database: an hourly rollup
of a busy hour can take minutes, and when a whole day was one transaction, a
restart or dropped connection discarded all of it. Retention then never reached
the delete step, raw spots piled up and the disk filled (November 2026).

A day is rolled up at most once. An interrupted run resumes by deleting the
remaining spots of an already-marked day without re-aggregating it. Spots
arriving more than the retention window late for a marked day are deleted
without being counted; PSK Reporter spots arrive in real time, so this is a
documented edge rather than an expected loss.
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, distinct, func, select
from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import (
    floor_to_day,
    lock_rollup_day,
    run_daily_aggregation,
    run_hourly_aggregation,
)
from app.analytics.aggregation.scheduler import HOUR, run_on_schedule
from app.infrastructure.database.models import AnalyticsBandHourly, Spot, SpotRetentionDay
from app.infrastructure.database.session import create_session
from app.logging.jobs import job_run
from app.logging.logger import get_logger

logger = get_logger(__name__)

DEFAULT_DELETE_BATCH_SIZE = 10_000
# Hourly so an expired day is removed soon after midnight UTC, not up to a day later.
RETENTION_INTERVAL_SECONDS = 60 * 60
# Minutes past each hour, clear of the hourly rollup at :15 (see the scheduler).
RETENTION_RUN_OFFSET = timedelta(minutes=40)


@dataclass(frozen=True)
class RetentionResult:
    cutoff: datetime
    days_processed: int
    spots_deleted: int


def retention_cutoff(now: datetime, retention_days: int) -> datetime:
    """Start of the oldest UTC day that is kept in full."""

    return floor_to_day(now) - timedelta(days=retention_days)


def oldest_spot_time(
    session: Session,
    *,
    at_or_after: datetime | None = None,
) -> datetime | None:
    query = select(func.min(Spot.observed_at))
    if at_or_after is not None:
        query = query.where(Spot.observed_at >= at_or_after)
    return session.execute(query).scalar_one_or_none()


def roll_up_missing_hours(session: Session, day_start: datetime) -> int:
    """Roll up the day's hours that have no hourly rollup, committing each.

    Returns the number of hours aggregated. An hour with no spots produces no
    rollup row, so it is aggregated again on every call; with no spots that is
    one cheap index probe.
    """

    day_end = day_start + timedelta(days=1)
    done = set(
        session.scalars(
            select(distinct(AnalyticsBandHourly.bucket_start)).where(
                AnalyticsBandHourly.bucket_start >= day_start,
                AnalyticsBandHourly.bucket_start < day_end,
            )
        )
    )
    aggregated = 0
    hour = day_start
    while hour < day_end:
        if hour not in done:
            run_hourly_aggregation(session, bucket_start=hour)
            session.commit()
            aggregated += 1
        hour += timedelta(hours=1)
    return aggregated


def roll_up_day_once(session: Session, day_start: datetime) -> bool:
    """Roll up a day unless already done; returns True if rolled up now.

    Missing hours are committed one at a time first (idempotent upserts, so
    an interrupted run just redoes the hours still missing). The daily rollup
    and the marker row are then written in one transaction, so a day is either
    fully rolled up and marked, or not marked. Once marked, the day is never
    re-aggregated: its raw spots may already be partly deleted, and
    recomputing would overwrite the rollups with lower counts.

    The day lock is shared with the daily incremental refresh, so the two
    never aggregate the same day's daily rollup concurrently.
    """

    if session.get(SpotRetentionDay, day_start) is not None:
        return False
    roll_up_missing_hours(session, day_start)

    lock_rollup_day(session, day_start)
    if session.get(SpotRetentionDay, day_start) is not None:
        return False
    run_daily_aggregation(session, bucket_start=day_start)
    session.add(SpotRetentionDay(day_start=day_start))
    return True


def delete_spots_between(
    session: Session,
    *,
    start_time: datetime,
    end_time: datetime,
    batch_size: int = DEFAULT_DELETE_BATCH_SIZE,
) -> int:
    """Delete spots observed in [start_time, end_time) in committed batches.

    Bounded on both sides so a late-arriving spot for an earlier day, which
    has not been rolled up yet, is left for the next run rather than lost.
    """

    if batch_size < 1:
        raise ValueError("batch_size must be positive")

    deleted = 0
    while True:
        batch = (
            select(Spot.id)
            .where(Spot.observed_at >= start_time, Spot.observed_at < end_time)
            .limit(batch_size)
        )
        result = cast(
            CursorResult[Any],
            session.execute(
                delete(Spot).where(Spot.id.in_(batch)).execution_options(synchronize_session=False)
            ),
        )
        session.commit()
        count = result.rowcount or 0
        deleted += count
        if count < batch_size:
            return deleted


def run_spot_retention(
    session: Session,
    *,
    now: datetime,
    retention_days: int,
    batch_size: int = DEFAULT_DELETE_BATCH_SIZE,
) -> RetentionResult:
    if retention_days < 1:
        raise ValueError("retention_days must be positive")

    cutoff = retention_cutoff(now, retention_days)
    days_processed = 0
    spots_deleted = 0

    oldest = oldest_spot_time(session)

    while oldest is not None and (day_start := floor_to_day(oldest)) < cutoff:
        rolled_up = roll_up_day_once(session, day_start)
        session.commit()

        day_end = day_start + timedelta(days=1)
        deleted = delete_spots_between(
            session, start_time=day_start, end_time=day_end, batch_size=batch_size
        )
        days_processed += 1
        spots_deleted += deleted

        logger.info(
            "Spot retention day processed",
            extra={
                "operation": "retention",
                "day": day_start.date().isoformat(),
                "rolled_up": rolled_up,
                "record_count": deleted,
            },
        )
        # Jump to the next day that has spots; history can have long gaps.
        oldest = oldest_spot_time(session, at_or_after=day_end)

    return RetentionResult(
        cutoff=cutoff,
        days_processed=days_processed,
        spots_deleted=spots_deleted,
    )


def run_retention_job(retention_days: int) -> None:
    """One scheduled retention pass; failures are logged, never raised."""

    with create_session() as session:
        try:
            with job_run(
                logger,
                "retention",
                operation="retention",
                retry_in_seconds=RETENTION_INTERVAL_SECONDS,
                retention_days=retention_days,
            ) as run:
                result = run_spot_retention(
                    session,
                    now=datetime.now(UTC),
                    retention_days=retention_days,
                )
                run.record(
                    cutoff=result.cutoff.isoformat(),
                    days_processed=result.days_processed,
                    record_count=result.spots_deleted,
                )
        except Exception:
            # job_run has logged the failure. Days already processed stay
            # committed; the next run resumes from the oldest remaining day.
            session.rollback()


async def run_retention_runtime(
    retention_days: int, *, heavy_jobs: asyncio.Lock | None = None
) -> None:
    """Retention at 40 minutes past each hour, never at startup.

    It can roll up a whole expiring day from raw spots, so it shares
    ``heavy_jobs`` with the hourly and daily rollups and never overlaps them.
    """

    async def job() -> None:
        # Blocking SQL; keep it off the event loop that serves MQTT intake.
        await asyncio.to_thread(run_retention_job, retention_days)

    await run_on_schedule(
        job, every=HOUR, offset=RETENTION_RUN_OFFSET, heavy_jobs=heavy_jobs or asyncio.Lock()
    )
