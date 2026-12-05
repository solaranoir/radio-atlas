"""Hourly rollups counted in the worker as spots are stored (issue #110).

Rolling up an hour from raw ``spots`` took 2-9.5 minutes per busy hour on the
production database's 0.1 CPU, which is what let retention fall behind and
fill the disk in November 2026. Instead, the ingestion worker counts each
stored batch into an in-memory accumulator for its UTC hour and writes that
hour's band and station rollups once the hour has closed. The result is the
same as ``run_hourly_aggregation`` over the same spots, unique counts
included: each hour keeps the exact set of (sender, receiver) pairs it saw.

An hour is only written from memory when the worker saw all of it: the
accumulator must have been running since before the hour began. Hours the
worker did not see in full (the hour a deploy or restart falls in) are left
to the raw-spot rollup, which the hourly refresh runs as a fallback for any
recent hour without a row in ``analytics_live_hours``.

Spots can arrive after their hour has closed. The hour is held open for
``grace`` after it ends; spots for it arriving later are counted as late. If
late spots exceed ``LATE_FALLBACK_FRACTION`` of the hour's spots, its marker
row is removed so the raw-spot fallback rebuilds it; otherwise the rollup
undercounts by those few spots, which the marker row records.

Only spots that were committed are counted, so spots the storage guard drops
or a failed write loses are missing from both the raw table and the rollup.
A single worker instance is assumed (see docs/deployment/Render.md).
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import AggregationCounts, floor_to_hour
from app.analytics.aggregation.persistence import upsert_band_rollups, upsert_station_rollups
from app.analytics.aggregation.station_tops import refresh_station_top
from app.domain import SpotObservation
from app.infrastructure.database.models import (
    AnalyticsBandHourly,
    AnalyticsLiveHour,
    AnalyticsStationHourly,
)

HOUR = timedelta(hours=1)
# How long an hour stays open after it ends, for spots that arrive late.
DEFAULT_GRACE = timedelta(minutes=10)
# More late spots than this share of an hour's spots sends it to the raw-spot
# fallback instead of keeping a rollup that undercounts.
LATE_FALLBACK_FRACTION = 0.001
# Written hours whose late spots are still tracked; later ones are only counted.
LATE_TRACKING_HOURS = 3
# Callsign ids are packed two to an int for the pair set.
_PAIR_SHIFT = 32


@dataclass
class _Snr:
    count: int = 0
    total: int = 0
    low: int | None = None
    high: int | None = None

    def add(self, value: int | None) -> None:
        if value is None:
            return
        self.count += 1
        self.total += value
        if self.low is None or value < self.low:
            self.low = value
        if self.high is None or value > self.high:
            self.high = value

    def fields(self) -> dict[str, Any]:
        return {
            "snr_sample_count": self.count,
            "snr_min_db": self.low,
            "snr_max_db": self.high,
            "snr_avg_db": self.total / self.count if self.count else None,
        }


@dataclass
class _Band:
    observation_count: int = 0
    senders: set[int] = field(default_factory=set)
    receivers: set[int] = field(default_factory=set)
    snr: _Snr = field(default_factory=_Snr)


@dataclass
class _Station:
    observation_count: int = 0
    snr: _Snr = field(default_factory=_Snr)


class HourAccumulator:
    """Counts for one UTC hour, matching ``run_hourly_aggregation``.

    Callsigns are interned to small ints so the per-hour pair set (which gives
    every station's unique counterparty count) stores one int per pair.
    """

    def __init__(self, bucket_start: datetime, *, complete: bool) -> None:
        self.bucket_start = bucket_start
        # True when the accumulator existed before the hour began.
        self.complete = complete
        self.observation_count = 0
        self._ids: dict[str, int] = {}
        self._callsigns: list[str] = []
        self._bands: dict[tuple[str, str], _Band] = {}
        self._senders: dict[int, _Station] = {}
        self._receivers: dict[int, _Station] = {}
        self._pairs: set[int] = set()

    def _id(self, callsign: str) -> int:
        found = self._ids.get(callsign)
        if found is None:
            found = len(self._callsigns)
            self._ids[callsign] = found
            self._callsigns.append(callsign)
        return found

    def add(self, spot: SpotObservation) -> None:
        sender = self._id(spot.sender_callsign)
        receiver = self._id(spot.receiver_callsign)
        snr = spot.snr_db
        self.observation_count += 1
        self._pairs.add(sender << _PAIR_SHIFT | receiver)

        if spot.band is not None:
            band = self._bands.get((spot.band, spot.mode))
            if band is None:
                band = self._bands[(spot.band, spot.mode)] = _Band()
            band.observation_count += 1
            band.senders.add(sender)
            band.receivers.add(receiver)
            band.snr.add(snr)

        for stations, station_id in ((self._senders, sender), (self._receivers, receiver)):
            station = stations.get(station_id)
            if station is None:
                station = stations[station_id] = _Station()
            station.observation_count += 1
            station.snr.add(snr)

    def band_rows(self) -> list[dict[str, Any]]:
        return [
            {
                "bucket_start": self.bucket_start,
                "band": band_name,
                "mode": mode,
                "observation_count": band.observation_count,
                "unique_sender_count": len(band.senders),
                "unique_receiver_count": len(band.receivers),
                **band.snr.fields(),
            }
            for (band_name, mode), band in sorted(self._bands.items())
        ]

    def station_rows(self) -> dict[str, list[dict[str, Any]]]:
        """Rows per direction for ``upsert_station_rollups``."""

        mask = (1 << _PAIR_SHIFT) - 1
        sender_counterparties: dict[int, int] = {}
        receiver_counterparties: dict[int, int] = {}
        for pair in self._pairs:
            sender = pair >> _PAIR_SHIFT
            receiver = pair & mask
            sender_counterparties[sender] = sender_counterparties.get(sender, 0) + 1
            receiver_counterparties[receiver] = receiver_counterparties.get(receiver, 0) + 1

        def rows(
            stations: dict[int, _Station], counterparties: dict[int, int]
        ) -> list[dict[str, Any]]:
            return [
                {
                    "bucket_start": self.bucket_start,
                    # Spots carry no station ids yet, as in the raw-spot rollup.
                    "station_id": None,
                    "callsign": self._callsigns[station_id],
                    "observation_count": station.observation_count,
                    "unique_counterparty_count": counterparties[station_id],
                    **station.snr.fields(),
                }
                for station_id, station in sorted(
                    stations.items(), key=lambda item: self._callsigns[item[0]]
                )
            ]

        return {
            "sender": rows(self._senders, sender_counterparties),
            "receiver": rows(self._receivers, receiver_counterparties),
        }


def write_hour(session: Session, hour: HourAccumulator) -> AggregationCounts:
    """Upsert one hour's rollups and leaderboard and mark it; caller commits.

    Rows already stored for the hour (from an earlier raw-spot rollup) are
    replaced; the worker saw every spot of a complete hour, so it has a row
    for every band, mode and callsign the raw rollup would.
    """

    band_rows = hour.band_rows()
    upsert_band_rollups(session, model=AnalyticsBandHourly, rows=band_rows)
    station_count = 0
    for direction, rows in hour.station_rows().items():
        upsert_station_rollups(
            session, model=AnalyticsStationHourly, rows=rows, direction=direction
        )
        station_count += len(rows)
    refresh_station_top(session, resolution="hour", bucket_start=hour.bucket_start)
    statement = insert(AnalyticsLiveHour).values(
        bucket_start=hour.bucket_start,
        observation_count=hour.observation_count,
        late_spot_count=0,
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[AnalyticsLiveHour.bucket_start],
            set_={
                "observation_count": statement.excluded.observation_count,
                "late_spot_count": 0,
            },
        )
    )
    return AggregationCounts(
        buckets=1,
        band_rows=len(band_rows),
        station_rows=station_count,
        spots_aggregated=sum(int(row["observation_count"]) for row in band_rows),
    )


@dataclass
class _Written:
    observation_count: int
    late: int = 0
    reported_late: int = 0
    fallen_back: bool = False


@dataclass(frozen=True)
class LateReport:
    """Late spots for a written hour since the last report."""

    bucket_start: datetime
    late_spot_count: int
    fall_back: bool


class LiveRollups:
    """The worker's open hours; thread-safe.

    ``add`` is called from the ingestion write thread after each committed
    batch; ``take_closed`` and ``late_reports`` from the flush job.
    """

    def __init__(self, *, started_at: datetime, grace: timedelta = DEFAULT_GRACE) -> None:
        self.started_at = started_at
        self.grace = grace
        self._lock = threading.Lock()
        self._open: dict[datetime, HourAccumulator] = {}
        self._written: dict[datetime, _Written] = {}
        # Spots for hours that were neither open nor tracked, e.g. very late.
        self.untracked_late_spots = 0

    def _is_closed(self, bucket_start: datetime, now: datetime) -> bool:
        return now >= bucket_start + HOUR + self.grace

    def add(self, spots: Iterable[SpotObservation], *, now: datetime | None = None) -> None:
        current = now or datetime.now(UTC)
        with self._lock:
            for spot in spots:
                bucket = floor_to_hour(spot.observed_at)
                hour = self._open.get(bucket)
                if hour is None:
                    written = self._written.get(bucket)
                    if written is not None:
                        written.late += 1
                        continue
                    if self._is_closed(bucket, current):
                        self.untracked_late_spots += 1
                        continue
                    hour = self._open[bucket] = HourAccumulator(
                        bucket, complete=bucket >= self.started_at
                    )
                hour.add(spot)

    def covers(self, bucket_start: datetime) -> bool:
        """True if this worker will write the hour from memory.

        The hourly raw-spot refresh skips such hours even before they are
        written, so a refresh that runs during the grace period does not scan
        them.
        """

        with self._lock:
            hour = self._open.get(bucket_start)
            if hour is not None:
                return hour.complete
            # Not open yet: covered if the worker was running when it began.
            return bucket_start >= self.started_at and bucket_start not in self._written

    def take_closed(self, *, now: datetime | None = None) -> list[HourAccumulator]:
        """Remove and return the hours past their grace period, oldest first.

        Incomplete hours are dropped here: the raw-spot fallback rebuilds them.
        """

        current = now or datetime.now(UTC)
        with self._lock:
            closed = sorted(bucket for bucket in self._open if self._is_closed(bucket, current))
            hours = [self._open.pop(bucket) for bucket in closed]
        return [hour for hour in hours if hour.complete]

    def restore(self, hour: HourAccumulator) -> None:
        """Put back an hour whose write failed, for the next flush to retry.

        Spots for it that arrived after ``take_closed`` were counted as
        untracked late spots and are not in it, so the retried write can
        undercount by those. Late tracking starts once the write succeeds.
        """

        with self._lock:
            self._open.setdefault(hour.bucket_start, hour)

    def mark_written(self, hour: HourAccumulator) -> None:
        with self._lock:
            self._written[hour.bucket_start] = _Written(hour.observation_count)
            for bucket in sorted(self._written)[:-LATE_TRACKING_HOURS]:
                del self._written[bucket]

    def late_reports(self) -> list[LateReport]:
        """Written hours that received late spots since the last call."""

        reports = []
        with self._lock:
            for bucket, written in sorted(self._written.items()):
                if written.late == written.reported_late or written.fallen_back:
                    continue
                written.reported_late = written.late
                fall_back = written.late > written.observation_count * LATE_FALLBACK_FRACTION
                written.fallen_back = fall_back
                reports.append(LateReport(bucket, written.late, fall_back))
        return reports


def record_late_spots(session: Session, report: LateReport) -> None:
    """Store an hour's late-spot count, or unmark it for the raw-spot fallback."""

    marker = AnalyticsLiveHour
    if report.fall_back:
        session.execute(delete(marker).where(marker.bucket_start == report.bucket_start))
        return
    session.execute(
        update(marker)
        .where(marker.bucket_start == report.bucket_start)
        .values(late_spot_count=report.late_spot_count)
    )
