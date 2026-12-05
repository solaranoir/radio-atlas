from datetime import UTC, datetime, timedelta

import pytest

from app.analytics.aggregation.live import (
    LATE_FALLBACK_FRACTION,
    LATE_TRACKING_HOURS,
    HourAccumulator,
    LiveRollups,
)
from app.domain import SpotObservation

HOUR = datetime(2026, 12, 4, 14, tzinfo=UTC)


def spot(
    sender: str = "K1ABC",
    receiver: str = "DL1XYZ",
    *,
    at: datetime = HOUR,
    band: str | None = "20m",
    mode: str = "FT8",
    snr: int | None = -10,
) -> SpotObservation:
    return SpotObservation(
        provider="psk_reporter",
        observed_at=at,
        sender_callsign=sender,
        receiver_callsign=receiver,
        band=band,
        mode=mode,
        snr_db=snr,
    )


def test_band_rows_count_unique_stations_and_snr() -> None:
    hour = HourAccumulator(HOUR, complete=True)
    for item in (
        spot("K1ABC", "DL1XYZ", snr=-10),
        spot("K1ABC", "EA5AAA", snr=-20),
        spot("W1AW", "DL1XYZ", snr=None),
        spot("W1AW", "DL1XYZ", mode="FT4", snr=3),
        spot("N0BAND", "DL1XYZ", band=None),
    ):
        hour.add(item)

    assert hour.observation_count == 5
    assert hour.band_rows() == [
        {
            "bucket_start": HOUR,
            "band": "20m",
            "mode": "FT4",
            "observation_count": 1,
            "unique_sender_count": 1,
            "unique_receiver_count": 1,
            "snr_sample_count": 1,
            "snr_min_db": 3,
            "snr_max_db": 3,
            "snr_avg_db": 3.0,
        },
        {
            "bucket_start": HOUR,
            "band": "20m",
            "mode": "FT8",
            "observation_count": 3,
            "unique_sender_count": 2,
            "unique_receiver_count": 2,
            "snr_sample_count": 2,
            "snr_min_db": -20,
            "snr_max_db": -10,
            "snr_avg_db": -15.0,
        },
    ]


def test_station_rows_include_spots_without_a_band() -> None:
    hour = HourAccumulator(HOUR, complete=True)
    for item in (
        spot("K1ABC", "DL1XYZ", snr=-10),
        spot("K1ABC", "DL1XYZ", mode="FT4", snr=-4),
        spot("K1ABC", "EA5AAA", band=None, snr=None),
        spot("W1AW", "DL1XYZ", snr=None),
    ):
        hour.add(item)

    rows = hour.station_rows()

    senders = {row["callsign"]: row for row in rows["sender"]}
    receivers = {row["callsign"]: row for row in rows["receiver"]}
    assert [row["callsign"] for row in rows["sender"]] == ["K1ABC", "W1AW"]
    assert senders["K1ABC"] == {
        "bucket_start": HOUR,
        "station_id": None,
        "callsign": "K1ABC",
        "observation_count": 3,
        "unique_counterparty_count": 2,
        "snr_sample_count": 2,
        "snr_min_db": -10,
        "snr_max_db": -4,
        "snr_avg_db": -7.0,
    }
    assert senders["W1AW"]["snr_avg_db"] is None
    assert receivers["DL1XYZ"]["observation_count"] == 3
    assert receivers["DL1XYZ"]["unique_counterparty_count"] == 2
    assert receivers["EA5AAA"]["unique_counterparty_count"] == 1


def test_callsign_both_sender_and_receiver_is_counted_per_direction() -> None:
    hour = HourAccumulator(HOUR, complete=True)
    hour.add(spot("K1ABC", "W1AW"))
    hour.add(spot("W1AW", "K1ABC"))

    rows = hour.station_rows()

    assert [(row["callsign"], row["unique_counterparty_count"]) for row in rows["sender"]] == [
        ("K1ABC", 1),
        ("W1AW", 1),
    ]
    assert [(row["callsign"], row["unique_counterparty_count"]) for row in rows["receiver"]] == [
        ("K1ABC", 1),
        ("W1AW", 1),
    ]


def test_hours_starting_after_the_worker_are_complete() -> None:
    live = LiveRollups(started_at=HOUR + timedelta(minutes=20))
    now = HOUR + timedelta(minutes=50)

    live.add([spot(at=HOUR + timedelta(minutes=30))], now=now)
    live.add([spot(at=HOUR + timedelta(hours=1, minutes=1))], now=now)

    assert not live.covers(HOUR)
    assert live.covers(HOUR + timedelta(hours=1))
    # Not started yet, but the worker is running: still covered.
    assert live.covers(HOUR + timedelta(hours=2))
    assert not live.covers(HOUR - timedelta(hours=1))


def test_take_closed_waits_for_the_grace_period_and_drops_incomplete_hours() -> None:
    live = LiveRollups(started_at=HOUR - timedelta(minutes=5), grace=timedelta(minutes=10))
    live.add([spot(at=HOUR - timedelta(minutes=1))], now=HOUR)
    live.add([spot(at=HOUR + timedelta(minutes=59))], now=HOUR + timedelta(minutes=59))

    assert live.take_closed(now=HOUR + timedelta(minutes=69)) == []
    closed = live.take_closed(now=HOUR + timedelta(minutes=70))

    # The hour before the worker started is dropped for the raw-spot fallback.
    assert [hour.bucket_start for hour in closed] == [HOUR]
    assert closed[0].observation_count == 1
    assert live.take_closed(now=HOUR + timedelta(hours=5)) == []


def test_spots_within_the_grace_period_count_in_their_hour() -> None:
    live = LiveRollups(started_at=HOUR - timedelta(hours=1))
    live.add([spot(at=HOUR)], now=HOUR)
    live.add([spot(at=HOUR + timedelta(minutes=59))], now=HOUR + timedelta(minutes=65))

    [closed] = live.take_closed(now=HOUR + timedelta(minutes=70))
    assert closed.observation_count == 2


def test_late_spots_are_reported_once_and_fall_back_above_the_threshold() -> None:
    live = LiveRollups(started_at=HOUR - timedelta(hours=1))
    live.add([spot(at=HOUR)] * 2000, now=HOUR)
    [hour] = live.take_closed(now=HOUR + timedelta(minutes=70))
    live.mark_written(hour)
    late_at = HOUR + timedelta(minutes=80)

    live.add([spot(at=HOUR + timedelta(minutes=30))] * 2, now=late_at)
    [report] = live.late_reports()
    assert (report.bucket_start, report.late_spot_count, report.fall_back) == (HOUR, 2, False)
    assert live.late_reports() == []
    assert not live.covers(HOUR)

    over = int(2000 * LATE_FALLBACK_FRACTION)
    live.add([spot(at=HOUR + timedelta(minutes=30))] * over, now=late_at)
    [report] = live.late_reports()
    assert (report.late_spot_count, report.fall_back) == (2 + over, True)
    # Once the hour falls back, later spots need no further reports.
    live.add([spot(at=HOUR)], now=late_at)
    assert live.late_reports() == []


def test_very_late_spots_for_untracked_hours_are_only_counted() -> None:
    live = LiveRollups(started_at=HOUR - timedelta(days=1))

    live.add([spot(at=HOUR)], now=HOUR + timedelta(hours=3))

    assert live.untracked_late_spots == 1
    assert live.take_closed(now=HOUR + timedelta(hours=3)) == []


def test_only_recent_written_hours_are_tracked() -> None:
    live = LiveRollups(started_at=HOUR - timedelta(days=1))
    hours = [HOUR + timedelta(hours=offset) for offset in range(LATE_TRACKING_HOURS + 1)]
    for bucket in hours:
        live.mark_written(HourAccumulator(bucket, complete=True))

    live.add([spot(at=hours[0])], now=hours[-1] + timedelta(hours=2))
    live.add([spot(at=hours[1])], now=hours[-1] + timedelta(hours=2))

    assert live.untracked_late_spots == 1
    assert [report.bucket_start for report in live.late_reports()] == [hours[1]]


def test_restore_puts_a_failed_hour_back() -> None:
    live = LiveRollups(started_at=HOUR - timedelta(hours=1))
    live.add([spot(at=HOUR)], now=HOUR)
    [hour] = live.take_closed(now=HOUR + timedelta(minutes=70))

    live.restore(hour)

    assert live.covers(HOUR)
    assert live.take_closed(now=HOUR + timedelta(minutes=71)) == [hour]


@pytest.mark.parametrize("complete", [True, False])
def test_covers_reports_an_open_hours_completeness(complete: bool) -> None:
    started = HOUR - timedelta(minutes=1) if complete else HOUR + timedelta(minutes=1)
    live = LiveRollups(started_at=started)
    live.add([spot(at=HOUR + timedelta(minutes=2))], now=HOUR + timedelta(minutes=3))

    assert live.covers(HOUR) is complete
