"""The worker's in-memory hourly rollups match the raw-spot rollup (#110)."""

import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import (
    live_hours_between,
    run_hourly_aggregation,
    run_hourly_incremental_refresh,
)
from app.analytics.aggregation.live import (
    HourAccumulator,
    LateReport,
    record_late_spots,
    write_hour,
)
from app.domain import SpotObservation
from app.infrastructure.database.models import (
    AnalyticsBandHourly,
    AnalyticsLiveHour,
    AnalyticsStationHourly,
    AnalyticsStationTopHourly,
    Provider,
    Spot,
)

HOUR = datetime(2026, 9, 21, 14, tzinfo=UTC)

BAND_COLUMNS = (
    "band",
    "mode",
    "observation_count",
    "unique_sender_count",
    "unique_receiver_count",
    "snr_sample_count",
    "snr_min_db",
    "snr_max_db",
    "snr_avg_db",
)
STATION_COLUMNS = (
    "direction",
    "callsign",
    "station_id",
    "observation_count",
    "unique_counterparty_count",
    "snr_sample_count",
    "snr_min_db",
    "snr_max_db",
    "snr_avg_db",
)


def random_spots(count: int, *, seed: int) -> list[SpotObservation]:
    """Skewed callsigns like PSK Reporter: some stations both send and receive."""

    rng = random.Random(seed)
    senders = [f"S{index}" for index in range(60)] + ["BOTH1", "BOTH2"]
    receivers = [f"R{index}" for index in range(15)] + ["BOTH1", "BOTH2"]
    spots = []
    for index in range(count):
        spots.append(
            SpotObservation(
                provider="psk_reporter",
                # Includes the neighbouring hours, which must not leak in.
                observed_at=HOUR + timedelta(seconds=rng.randrange(-600, 3600 + 600)),
                sender_callsign=senders[int(len(senders) * rng.random() ** 2)],
                receiver_callsign=receivers[int(len(receivers) * rng.random() ** 3)],
                # Unique, as the spots table's fallback identity requires.
                frequency_hz=14_000_000 + index,
                band=rng.choice(["20m", "15m", "10m", None]),
                mode=rng.choice(["FT8", "FT4", "CW"]),
                snr_db=None if rng.random() < 0.1 else rng.randint(-24, 10),
            )
        )
    return spots


def store(session: Session, spots: list[SpotObservation]) -> None:
    provider = session.scalars(select(Provider).where(Provider.name == "live_rollup_test")).first()
    if provider is None:
        provider = Provider(name="live_rollup_test", display_name="Live", provider_type="spot")
        session.add(provider)
        session.flush()
    session.add_all(
        Spot(
            provider_id=provider.id,
            sender_callsign=item.sender_callsign,
            receiver_callsign=item.receiver_callsign,
            frequency_hz=item.frequency_hz,
            band=item.band,
            mode=item.mode,
            snr_db=item.snr_db,
            observed_at=item.observed_at,
        )
        for item in spots
    )
    session.flush()


def snapshot(session: Session) -> dict[str, Any]:
    def rows(model: Any, columns: tuple[str, ...]) -> list[tuple[Any, ...]]:
        found = session.scalars(select(model).where(model.bucket_start == HOUR)).all()
        return sorted(
            tuple(
                pytest.approx(getattr(row, name))
                if name == "snr_avg_db" and getattr(row, name) is not None
                else getattr(row, name)
                for name in columns
            )
            for row in found
        )

    tops = session.execute(
        select(AnalyticsStationTopHourly.callsign, AnalyticsStationTopHourly.observation_count)
        .where(AnalyticsStationTopHourly.bucket_start == HOUR)
        .order_by(AnalyticsStationTopHourly.callsign)
    ).all()
    return {
        "band": rows(AnalyticsBandHourly, BAND_COLUMNS),
        "station": rows(AnalyticsStationHourly, STATION_COLUMNS),
        "top": [tuple(row) for row in tops],
    }


def clear_rollups(session: Session) -> None:
    for model in (AnalyticsBandHourly, AnalyticsStationHourly, AnalyticsStationTopHourly):
        session.execute(delete(model).where(model.bucket_start == HOUR))
    session.flush()


def accumulate(spots: list[SpotObservation]) -> HourAccumulator:
    hour = HourAccumulator(HOUR, complete=True)
    for item in spots:
        if HOUR <= item.observed_at < HOUR + timedelta(hours=1):
            hour.add(item)
    return hour


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_live_rollups_match_the_raw_spot_rollup(db_session: Session, seed: int) -> None:
    spots = random_spots(3000, seed=seed)
    store(db_session, spots)
    clear_rollups(db_session)

    run_hourly_aggregation(db_session, bucket_start=HOUR)
    db_session.flush()
    from_spots = snapshot(db_session)
    clear_rollups(db_session)

    counts = write_hour(db_session, accumulate(spots))
    db_session.flush()
    from_memory = snapshot(db_session)

    assert from_spots["band"] and from_spots["station"]
    assert from_memory == from_spots
    assert counts.band_rows == len(from_spots["band"])
    assert counts.station_rows == len(from_spots["station"])


def test_live_rollups_replace_an_earlier_raw_spot_rollup(db_session: Session) -> None:
    spots = random_spots(1000, seed=7)
    # A raw rollup over part of the hour, as a fallback before a restart leaves.
    store(db_session, spots[:200])
    clear_rollups(db_session)
    run_hourly_aggregation(db_session, bucket_start=HOUR)
    store(db_session, spots[200:])

    write_hour(db_session, accumulate(spots))
    db_session.flush()
    from_memory = snapshot(db_session)
    clear_rollups(db_session)
    run_hourly_aggregation(db_session, bucket_start=HOUR)
    db_session.flush()

    assert from_memory == snapshot(db_session)


def test_written_hours_are_marked_and_skipped_by_the_refresh(db_session: Session) -> None:
    spots = random_spots(500, seed=11)
    store(db_session, spots)
    hour = accumulate(spots)

    write_hour(db_session, hour)
    db_session.flush()

    marker = db_session.get(AnalyticsLiveHour, HOUR)
    assert marker is not None
    assert (marker.observation_count, marker.late_spot_count) == (hour.observation_count, 0)
    assert live_hours_between(db_session, HOUR, HOUR + timedelta(hours=1)) == {HOUR}

    counts = run_hourly_incremental_refresh(
        db_session, now=HOUR + timedelta(hours=1, minutes=5), lookback_hours=2
    )
    # The hour before has spots from random_spots' spill-over and is rolled up.
    assert (counts.buckets, counts.hours_skipped) == (1, 1)


def test_late_spots_update_the_marker_or_remove_it(db_session: Session) -> None:
    write_hour(db_session, accumulate(random_spots(100, seed=5)))
    db_session.flush()

    record_late_spots(db_session, LateReport(HOUR, 3, fall_back=False))
    db_session.flush()
    marker = db_session.get(AnalyticsLiveHour, HOUR)
    assert marker is not None
    db_session.refresh(marker)
    assert marker.late_spot_count == 3

    record_late_spots(db_session, LateReport(HOUR, 9, fall_back=True))
    db_session.flush()
    db_session.expunge_all()
    assert db_session.get(AnalyticsLiveHour, HOUR) is None
