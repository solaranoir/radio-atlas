"""When the worker's database-heavy jobs run.

Jobs run at fixed UTC times, never at startup, and one at a time. Every merge
to main redeploys the worker. When jobs ran at startup, each deploy began a
two-day daily rollup (about 100 minutes of raw-spot scans on the 0.1 CPU
database) next to the hourly rollup and live ingestion. On 2026-12-05 four
deploys near the 14:00 UTC peak ended with Postgres killed for memory.

- Hourly rollup: 15 minutes past each hour, after the worker has written the
  finished hour from memory (10 minutes past).
- Daily rollup: 02:00 UTC, in the quietest hours. A missed run is covered by
  the next, which rebuilds the last two completed days.
- Spot retention (``app.ingestion.retention``): 40 minutes past each hour.

``heavy_jobs`` is held while any of them runs. A job that comes due while
another holds it waits, then computes its next time from when it finished,
so runs are skipped rather than stacked.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

HOURLY_AGGREGATION_INTERVAL_SECONDS = 60 * 60
DAILY_AGGREGATION_INTERVAL_SECONDS = 24 * 60 * 60

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
HOURLY_RUN_OFFSET = timedelta(minutes=15)
DAILY_RUN_OFFSET = timedelta(hours=2)

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def next_run_after(now: datetime, *, every: timedelta, offset: timedelta) -> datetime:
    """The first time after ``now`` that is ``offset`` past a multiple of ``every`` (UTC)."""

    periods = (now - _EPOCH - offset) // every
    return _EPOCH + offset + (periods + 1) * every


async def run_on_schedule(
    job: Callable[[], Awaitable[None]],
    *,
    every: timedelta,
    offset: timedelta,
    heavy_jobs: asyncio.Lock,
    now: Callable[[], datetime] = _utcnow,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Run ``job`` at each scheduled time, holding ``heavy_jobs`` while it runs."""

    while True:
        due = next_run_after(now(), every=every, offset=offset)
        await sleep(max((due - now()).total_seconds(), 0.0))
        async with heavy_jobs:
            await job()


async def run_aggregation_schedules(
    hourly_job: Callable[[], Awaitable[None]],
    daily_job: Callable[[], Awaitable[None]],
    *,
    heavy_jobs: asyncio.Lock,
) -> None:
    async with asyncio.TaskGroup() as task_group:
        task_group.create_task(
            run_on_schedule(hourly_job, every=HOUR, offset=HOURLY_RUN_OFFSET, heavy_jobs=heavy_jobs)
        )
        task_group.create_task(
            run_on_schedule(daily_job, every=DAY, offset=DAILY_RUN_OFFSET, heavy_jobs=heavy_jobs)
        )
