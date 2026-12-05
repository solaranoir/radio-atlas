import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.analytics.aggregation.scheduler import (
    DAILY_RUN_OFFSET,
    DAY,
    HOUR,
    HOURLY_RUN_OFFSET,
    next_run_after,
    run_aggregation_schedules,
    run_on_schedule,
)

T = datetime(2026, 12, 5, 15, 38, 26, tzinfo=UTC)


class Stop(Exception):
    pass


@pytest.mark.parametrize(
    ("now", "every", "offset", "expected"),
    [
        # A deploy at 15:38 waits for 16:15, not now.
        (T, HOUR, timedelta(minutes=15), T.replace(hour=16, minute=15, second=0)),
        (
            T.replace(minute=10, second=0),
            HOUR,
            timedelta(minutes=15),
            T.replace(minute=15, second=0),
        ),
        # Exactly on time means the next one.
        (
            T.replace(minute=15, second=0),
            HOUR,
            timedelta(minutes=15),
            T.replace(hour=16, minute=15, second=0),
        ),
        # Daily at 02:00 UTC: tomorrow if today's has passed.
        (T, DAY, timedelta(hours=2), datetime(2026, 12, 6, 2, tzinfo=UTC)),
        (
            datetime(2026, 12, 6, 1, 59, tzinfo=UTC),
            DAY,
            timedelta(hours=2),
            datetime(2026, 12, 6, 2, tzinfo=UTC),
        ),
    ],
)
def test_next_run_after(
    now: datetime, every: timedelta, offset: timedelta, expected: datetime
) -> None:
    assert next_run_after(now, every=every, offset=offset) == expected


def test_next_run_after_works_in_any_timezone() -> None:
    pacific = T.astimezone(datetime(2026, 1, 1, tzinfo=UTC).astimezone().tzinfo)

    assert next_run_after(pacific, every=DAY, offset=DAILY_RUN_OFFSET) == datetime(
        2026, 12, 6, 2, tzinfo=UTC
    )


async def test_jobs_wait_for_their_time_and_never_run_at_startup() -> None:
    clock = [T]
    sleeps: list[float] = []
    runs: list[datetime] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise Stop
        clock[0] += timedelta(seconds=seconds)

    async def job() -> None:
        runs.append(clock[0])
        clock[0] += timedelta(minutes=5)  # The job takes five minutes.

    with pytest.raises(Stop):
        await run_on_schedule(
            job,
            every=HOUR,
            offset=HOURLY_RUN_OFFSET,
            heavy_jobs=asyncio.Lock(),
            now=lambda: clock[0],
            sleep=sleep,
        )

    assert runs == [
        T.replace(hour=16, minute=15, second=0),
        T.replace(hour=17, minute=15, second=0),
    ]
    assert sleeps[0] == (runs[0] - T).total_seconds()
    assert sleeps[1] == 55 * 60


async def test_jobs_take_turns_with_the_shared_lock() -> None:
    heavy_jobs = asyncio.Lock()
    running: list[str] = []
    overlaps: list[tuple[str, ...]] = []
    finished = asyncio.Event()
    done: list[str] = []

    def job(name: str) -> AsyncMock:
        async def run() -> None:
            running.append(name)
            overlaps.append(tuple(running))
            await asyncio.sleep(0.01)
            running.remove(name)
            done.append(name)
            if len(done) == 2:
                finished.set()
            await asyncio.Event().wait()  # Hold the lock until cancelled.

        return AsyncMock(side_effect=run)

    async def no_wait(_: float) -> None:
        await asyncio.sleep(0)

    first, second = job("daily"), job("hourly")

    async def run_both() -> None:
        async with asyncio.TaskGroup() as tasks:
            for each in (first, second):
                tasks.create_task(
                    run_on_schedule(
                        each,
                        every=HOUR,
                        offset=HOURLY_RUN_OFFSET,
                        heavy_jobs=heavy_jobs,
                        sleep=no_wait,
                    )
                )

    task = asyncio.create_task(run_both())
    with pytest.raises(TimeoutError):
        # The first job never releases the lock, so the second never starts.
        await asyncio.wait_for(finished.wait(), timeout=0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert overlaps == [("daily",)]
    second.assert_not_awaited()


async def test_aggregation_schedules_run_hourly_and_daily_at_their_offsets() -> None:
    hourly_job, daily_job = AsyncMock(), AsyncMock()
    heavy_jobs = asyncio.Lock()

    with patch(
        "app.analytics.aggregation.scheduler.run_on_schedule", new_callable=AsyncMock
    ) as schedule:
        await run_aggregation_schedules(hourly_job, daily_job, heavy_jobs=heavy_jobs)

    schedule.assert_any_await(
        hourly_job, every=HOUR, offset=timedelta(minutes=15), heavy_jobs=heavy_jobs
    )
    schedule.assert_any_await(
        daily_job, every=DAY, offset=timedelta(hours=2), heavy_jobs=heavy_jobs
    )
    assert schedule.await_count == 2
