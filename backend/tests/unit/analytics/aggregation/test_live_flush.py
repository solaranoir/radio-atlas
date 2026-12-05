from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import AggregationCounts
from app.analytics.aggregation.live import LiveRollups
from app.analytics.aggregation.runtime import flush_live_rollups, run_hourly_job
from app.domain import SpotObservation

HOUR = datetime(2026, 12, 4, 14, tzinfo=UTC)
CLOSED = HOUR + timedelta(minutes=70)


def spot(at: datetime = HOUR) -> SpotObservation:
    return SpotObservation(
        provider="psk_reporter",
        observed_at=at,
        sender_callsign="K1ABC",
        receiver_callsign="DL1XYZ",
        band="20m",
        mode="FT8",
    )


def live_with_one_hour() -> LiveRollups:
    live = LiveRollups(started_at=HOUR - timedelta(hours=1))
    live.add([spot()], now=HOUR)
    return live


def test_flush_writes_closed_hours_and_marks_them() -> None:
    live = live_with_one_hour()
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.write_hour",
            return_value=AggregationCounts(buckets=1),
        ) as write,
    ):
        create_session.return_value.__enter__.return_value = session
        flush_live_rollups(live, now=HOUR + timedelta(minutes=30))
        write.assert_not_called()
        flush_live_rollups(live, now=CLOSED)

    [hour] = [call.args[1] for call in write.call_args_list]
    assert hour.bucket_start == HOUR
    session.commit.assert_called_once_with()
    # Written: later spots for it are late, not a new open hour.
    live.add([spot()], now=CLOSED)
    assert [report.late_spot_count for report in live.late_reports()] == [1]


def test_failed_write_is_rolled_back_and_retried() -> None:
    live = live_with_one_hour()
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.write_hour",
            side_effect=[RuntimeError("database unavailable"), AggregationCounts(buckets=1)],
        ) as write,
        patch("app.analytics.aggregation.runtime.logger") as logger,
    ):
        create_session.return_value.__enter__.return_value = session
        flush_live_rollups(live, now=CLOSED)
        assert live.covers(HOUR)
        flush_live_rollups(live, now=CLOSED + timedelta(minutes=1))

    assert write.call_count == 2
    session.rollback.assert_called_once_with()
    assert logger.error.call_args.kwargs["extra"]["job"] == "aggregation.live_hourly"


def test_late_spots_are_recorded() -> None:
    live = live_with_one_hour()
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.write_hour",
            return_value=AggregationCounts(buckets=1),
        ),
        patch("app.analytics.aggregation.runtime.record_late_spots") as record,
        patch("app.analytics.aggregation.runtime.logger") as logger,
    ):
        create_session.return_value.__enter__.return_value = session
        flush_live_rollups(live, now=CLOSED)
        live.add([spot()], now=CLOSED)
        flush_live_rollups(live, now=CLOSED + timedelta(minutes=1))

    [report] = [call.args[1] for call in record.call_args_list]
    # One late spot on a one-spot hour is over the threshold.
    assert (report.bucket_start, report.late_spot_count, report.fall_back) == (HOUR, 1, True)
    assert logger.warning.call_args.kwargs["extra"]["fall_back"] is True
    assert session.commit.call_count == 2


@pytest.mark.asyncio
async def test_hourly_job_skips_hours_the_worker_covers() -> None:
    live = MagicMock(spec=LiveRollups)
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.runtime.create_session") as create_session,
        patch(
            "app.analytics.aggregation.runtime.run_hourly_incremental_refresh",
            return_value=AggregationCounts(),
        ) as refresh,
    ):
        create_session.return_value.__enter__.return_value = session
        await run_hourly_job(live)

    assert refresh.call_args.kwargs["covered_live"] == live.covers
