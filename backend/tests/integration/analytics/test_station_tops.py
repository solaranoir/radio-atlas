from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.aggregation import station_tops
from app.analytics.aggregation.station_tops import (
    backfill_station_tops,
    missing_station_top_buckets,
    refresh_station_top,
)
from app.analytics.statistics.service import StatisticsService
from app.infrastructure.database.models import (
    AnalyticsBandDaily,
    AnalyticsBandHourly,
    AnalyticsStationDaily,
    AnalyticsStationHourly,
    AnalyticsStationTopDaily,
    AnalyticsStationTopHourly,
)

HOUR = datetime(2033, 5, 6, 10, tzinfo=UTC)
DAY = datetime(2033, 5, 6, tzinfo=UTC)


def _band(
    model: type[AnalyticsBandHourly] | type[AnalyticsBandDaily], bucket: datetime
) -> AnalyticsBandHourly | AnalyticsBandDaily:
    return model(
        bucket_start=bucket,
        band="20m",
        mode="FT8",
        observation_count=1,
        unique_sender_count=1,
        unique_receiver_count=1,
        snr_sample_count=0,
    )


def _station(
    model: type[AnalyticsStationHourly] | type[AnalyticsStationDaily],
    bucket: datetime,
    callsign: str,
    direction: str,
    count: int,
) -> AnalyticsStationHourly | AnalyticsStationDaily:
    return model(
        bucket_start=bucket,
        callsign=callsign,
        direction=direction,
        observation_count=count,
        unique_counterparty_count=1,
        snr_sample_count=0,
    )


def _tops(
    session: Session,
    model: type[AnalyticsStationTopHourly] | type[AnalyticsStationTopDaily],
    bucket: datetime,
) -> list[tuple[str, int]]:
    rows = session.execute(
        select(model.callsign, model.observation_count)
        .where(model.bucket_start == bucket)
        .order_by(model.observation_count.desc(), model.callsign)
    )
    return [(callsign, count) for callsign, count in rows]


def test_refresh_sums_directions_caps_size_and_breaks_ties_by_callsign(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(station_tops, "STATION_TOP_SIZE", 3)
    db_session.add_all(
        [
            _station(AnalyticsStationHourly, HOUR, "A1", "sender", 5),
            _station(AnalyticsStationHourly, HOUR, "A1", "receiver", 4),
            _station(AnalyticsStationHourly, HOUR, "B2", "sender", 6),
            _station(AnalyticsStationHourly, HOUR, "C3", "receiver", 6),
            _station(AnalyticsStationHourly, HOUR, "D4", "sender", 1),
            # Another hour is not counted.
            _station(AnalyticsStationHourly, HOUR + timedelta(hours=1), "D4", "sender", 99),
        ]
    )
    db_session.flush()

    refresh_station_top(db_session, resolution="hour", bucket_start=HOUR)

    assert _tops(db_session, AnalyticsStationTopHourly, HOUR) == [
        ("A1", 9),
        ("B2", 6),
        ("C3", 6),
    ]


def test_refresh_replaces_the_previous_leaderboard(db_session: Session) -> None:
    row = _station(AnalyticsStationDaily, DAY, "A1", "sender", 5)
    db_session.add(row)
    db_session.flush()
    refresh_station_top(db_session, resolution="day", bucket_start=DAY)

    row.observation_count = 7
    db_session.add(_station(AnalyticsStationDaily, DAY, "B2", "sender", 3))
    db_session.flush()
    refresh_station_top(db_session, resolution="day", bucket_start=DAY)

    assert _tops(db_session, AnalyticsStationTopDaily, DAY) == [("A1", 7), ("B2", 3)]


def test_backfill_fills_missing_buckets_newest_first(db_session: Session) -> None:
    hours = [HOUR, HOUR + timedelta(hours=1), HOUR + timedelta(hours=2)]
    for hour in hours:
        db_session.add(_band(AnalyticsBandHourly, hour))
        db_session.add(_station(AnalyticsStationHourly, hour, "A1", "sender", 2))
    db_session.add(_band(AnalyticsBandDaily, DAY))
    db_session.add(_station(AnalyticsStationDaily, DAY, "A1", "sender", 6))
    db_session.flush()
    refresh_station_top(db_session, resolution="hour", bucket_start=hours[1])
    db_session.flush()

    missing = missing_station_top_buckets(db_session, resolution="hour", limit=10)
    assert [bucket for bucket in missing if bucket in hours] == [hours[2], hours[0]]

    counts = backfill_station_tops(db_session, max_hourly=1, max_daily=5)
    assert counts["hourly_buckets"] == 1
    assert _tops(db_session, AnalyticsStationTopHourly, hours[2]) == [("A1", 2)]
    assert _tops(db_session, AnalyticsStationTopDaily, DAY) == [("A1", 6)]

    backfill_station_tops(db_session, max_hourly=100, max_daily=100)
    assert not [
        bucket
        for bucket in missing_station_top_buckets(db_session, resolution="hour", limit=100)
        if bucket in hours
    ]


def test_leaderboard_sums_bucket_leaderboards_across_the_range(db_session: Session) -> None:
    second = HOUR + timedelta(hours=1)
    db_session.add_all(
        [
            _station(AnalyticsStationHourly, HOUR, "A1", "sender", 5),
            _station(AnalyticsStationHourly, HOUR, "B2", "sender", 4),
            _station(AnalyticsStationHourly, second, "B2", "receiver", 4),
            _station(AnalyticsStationHourly, second, "C3", "sender", 1),
            # Outside the range.
            _station(AnalyticsStationHourly, second + timedelta(hours=1), "C3", "sender", 50),
        ]
    )
    db_session.flush()
    for bucket in (HOUR, second, second + timedelta(hours=1)):
        refresh_station_top(db_session, resolution="hour", bucket_start=bucket)
    db_session.flush()

    top = StatisticsService(db_session).get_top_station_callsigns(
        start_time=HOUR,
        end_time=second + timedelta(hours=1),
        resolution="hour",
        limit=2,
    )

    assert top == ["B2", "A1"]
