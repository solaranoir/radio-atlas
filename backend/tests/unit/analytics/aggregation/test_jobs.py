from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import (
    ROLLUP_DAY_LOCK_NAMESPACE,
    AggregationCounts,
    floor_to_day,
    floor_to_hour,
    lock_rollup_day,
    run_daily_aggregation,
    run_daily_backfill,
    run_daily_incremental_refresh,
    run_hourly_aggregation,
    run_hourly_backfill,
    run_hourly_incremental_refresh,
)


def test_hourly_aggregation_executes_rollup_and_leaderboard_queries() -> None:
    # Band, sender and receiver rollups, then the leaderboard's delete and insert.
    session = MagicMock(spec=Session)

    run_hourly_aggregation(
        session,
        bucket_start=datetime(
            2026,
            9,
            19,
            14,
            37,
            tzinfo=UTC,
        ),
    )

    assert session.execute.call_count == 5


def test_daily_aggregation_executes_rollup_and_leaderboard_queries() -> None:
    # Band, sender and receiver rollups, then the leaderboard's delete and insert.
    session = MagicMock(spec=Session)

    run_daily_aggregation(
        session,
        bucket_start=datetime(
            2026,
            9,
            19,
            14,
            37,
            tzinfo=UTC,
        ),
    )

    assert session.execute.call_count == 5


def test_floor_to_hour_normalizes_to_utc_hour() -> None:
    value = datetime(
        2026,
        9,
        19,
        14,
        37,
        42,
        123456,
        tzinfo=UTC,
    )

    assert floor_to_hour(value) == datetime(
        2026,
        9,
        19,
        14,
        0,
        tzinfo=UTC,
    )


def test_floor_to_day_normalizes_to_utc_midnight() -> None:
    value = datetime(
        2026,
        9,
        19,
        14,
        37,
        42,
        123456,
        tzinfo=UTC,
    )

    assert floor_to_day(value) == datetime(
        2026,
        9,
        19,
        0,
        0,
        tzinfo=UTC,
    )


def test_hourly_backfill_processes_each_completed_bucket() -> None:
    session = MagicMock(spec=Session)

    with patch("app.analytics.aggregation.jobs.run_hourly_aggregation") as run_hourly:
        run_hourly_backfill(
            session,
            start_time=datetime(2026, 9, 19, 10, 0, tzinfo=UTC),
            end_time=datetime(2026, 9, 19, 13, 0, tzinfo=UTC),
        )

    assert run_hourly.call_count == 3

    processed_buckets = [call.kwargs["bucket_start"] for call in run_hourly.call_args_list]

    assert processed_buckets == [
        datetime(2026, 9, 19, 10, 0, tzinfo=UTC),
        datetime(2026, 9, 19, 11, 0, tzinfo=UTC),
        datetime(2026, 9, 19, 12, 0, tzinfo=UTC),
    ]


def test_daily_backfill_processes_each_completed_bucket() -> None:
    session = MagicMock(spec=Session)

    with patch("app.analytics.aggregation.jobs.run_daily_aggregation") as run_daily:
        run_daily_backfill(
            session,
            start_time=datetime(2026, 9, 17, 0, 0, tzinfo=UTC),
            end_time=datetime(2026, 9, 20, 0, 0, tzinfo=UTC),
        )

    assert run_daily.call_count == 3

    processed_buckets = [call.kwargs["bucket_start"] for call in run_daily.call_args_list]

    assert processed_buckets == [
        datetime(2026, 9, 17, 0, 0, tzinfo=UTC),
        datetime(2026, 9, 18, 0, 0, tzinfo=UTC),
        datetime(2026, 9, 19, 0, 0, tzinfo=UTC),
    ]


def test_hourly_incremental_refresh_reprocesses_completed_buckets() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.jobs.live_hours_between", return_value=set()),
        patch(
            "app.analytics.aggregation.jobs.run_hourly_aggregation",
            return_value=AggregationCounts(buckets=1),
        ) as run_hourly,
    ):
        counts = run_hourly_incremental_refresh(
            session,
            now=datetime(2026, 9, 19, 14, 37, tzinfo=UTC),
            lookback_hours=2,
        )

    assert [call.kwargs["bucket_start"] for call in run_hourly.call_args_list] == [
        datetime(2026, 9, 19, 12, 0, tzinfo=UTC),
        datetime(2026, 9, 19, 13, 0, tzinfo=UTC),
    ]
    assert (counts.buckets, counts.hours_skipped) == (2, 0)


def test_hourly_incremental_refresh_skips_hours_counted_in_the_worker() -> None:
    session = MagicMock(spec=Session)
    written = datetime(2026, 9, 19, 11, 0, tzinfo=UTC)
    pending = datetime(2026, 9, 19, 13, 0, tzinfo=UTC)

    with (
        patch(
            "app.analytics.aggregation.jobs.live_hours_between", return_value={written}
        ) as live_hours,
        patch(
            "app.analytics.aggregation.jobs.run_hourly_aggregation",
            return_value=AggregationCounts(buckets=1),
        ) as run_hourly,
    ):
        counts = run_hourly_incremental_refresh(
            session,
            now=datetime(2026, 9, 19, 14, 37, tzinfo=UTC),
            lookback_hours=3,
            covered_live=lambda hour: hour == pending,
        )

    live_hours.assert_called_once_with(
        session,
        datetime(2026, 9, 19, 11, 0, tzinfo=UTC),
        datetime(2026, 9, 19, 14, 0, tzinfo=UTC),
    )
    assert [call.kwargs["bucket_start"] for call in run_hourly.call_args_list] == [
        datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    ]
    assert (counts.buckets, counts.hours_skipped) == (1, 2)


def test_daily_incremental_refresh_reprocesses_completed_buckets() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.jobs.lock_rollup_day") as lock,
        patch("app.analytics.aggregation.jobs.is_day_retained", return_value=False),
        patch("app.analytics.aggregation.jobs.run_daily_aggregation") as run_daily,
    ):
        run_daily_incremental_refresh(
            session,
            now=datetime(2026, 9, 19, 14, 37, tzinfo=UTC),
            lookback_days=2,
        )

    days = [datetime(2026, 9, 17, tzinfo=UTC), datetime(2026, 9, 18, tzinfo=UTC)]
    assert [c.args[1] for c in lock.call_args_list] == days
    assert [c.kwargs["bucket_start"] for c in run_daily.call_args_list] == days


def test_daily_incremental_refresh_skips_days_already_rolled_up_by_retention() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.jobs.lock_rollup_day") as lock,
        patch(
            "app.analytics.aggregation.jobs.is_day_retained",
            side_effect=[True, False],
        ),
        patch("app.analytics.aggregation.jobs.run_daily_aggregation") as run_daily,
    ):
        run_daily_incremental_refresh(
            session,
            now=datetime(2026, 9, 19, 14, 37, tzinfo=UTC),
            lookback_days=2,
        )

    assert lock.call_count == 2
    run_daily.assert_called_once_with(session, bucket_start=datetime(2026, 9, 18, tzinfo=UTC))


def test_lock_rollup_day_uses_the_utc_day_number() -> None:
    session = MagicMock(spec=Session)

    lock_rollup_day(session, datetime(1970, 1, 3, 15, 0, tzinfo=UTC))

    params = session.execute.call_args.args[1]
    assert params == {"namespace": ROLLUP_DAY_LOCK_NAMESPACE, "day": 2}
