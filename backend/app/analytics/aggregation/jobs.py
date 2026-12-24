from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.analytics.aggregation.persistence import (
    upsert_band_rollups,
    upsert_station_rollups,
)
from app.analytics.aggregation.queries import (
    build_daily_band_aggregation_query,
    build_daily_band_from_hourly_query,
    build_daily_station_aggregation_query,
    build_daily_station_from_hourly_query,
    build_hourly_band_aggregation_query,
    build_hourly_station_aggregation_query,
    count_hourly_band_buckets,
)
from app.analytics.aggregation.station_tops import refresh_station_top
from app.infrastructure.database.models import (
    AnalyticsBandDaily,
    AnalyticsBandHourly,
    AnalyticsLiveHour,
    AnalyticsStationDaily,
    AnalyticsStationHourly,
    SpotRetentionDay,
)

# Namespace for per-day advisory locks shared by the daily refresh and the
# retention job ("RADA" as int4). The second key is the UTC day number.
ROLLUP_DAY_LOCK_NAMESPACE = 0x52414441
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass
class AggregationCounts:
    """What an aggregation run wrote, for the job's completion log."""

    buckets: int = 0
    band_rows: int = 0
    station_rows: int = 0
    spots_aggregated: int = 0
    days_skipped: int = 0
    hours_skipped: int = 0

    def add(self, other: "AggregationCounts") -> None:
        self.buckets += other.buckets
        self.band_rows += other.band_rows
        self.station_rows += other.station_rows
        self.spots_aggregated += other.spots_aggregated
        self.days_skipped += other.days_skipped
        self.hours_skipped += other.hours_skipped

    def as_log_fields(self) -> dict[str, int]:
        return {
            "buckets": self.buckets,
            "band_rows": self.band_rows,
            "station_rows": self.station_rows,
            "spots_aggregated": self.spots_aggregated,
            "days_skipped": self.days_skipped,
            "hours_skipped": self.hours_skipped,
        }


def _bucket_counts(band_rows: list[dict[str, Any]], station_rows: int) -> AggregationCounts:
    return AggregationCounts(
        buckets=1,
        band_rows=len(band_rows),
        station_rows=station_rows,
        # Band rollups skip spots without a band, so this counts band-resolved spots.
        spots_aggregated=sum(int(row["observation_count"]) for row in band_rows),
    )


def floor_to_hour(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(
        minute=0,
        second=0,
        microsecond=0,
    )


def floor_to_day(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )


def lock_rollup_day(session: Session, day_start: datetime) -> None:
    """Serialize work on one UTC day's rollups until the transaction ends.

    The daily refresh and the retention job both take this lock before
    deciding whether a day may be (re)aggregated from raw spots. Retention
    marks a day and only then deletes its spots, so a refresh holding the
    lock either sees the day unmarked with all its spots, or sees the marker
    and skips the day; it never aggregates a partly deleted day.
    """

    day_number = (floor_to_day(day_start) - _EPOCH).days
    session.execute(
        text("SELECT pg_advisory_xact_lock(CAST(:namespace AS integer), CAST(:day AS integer))"),
        {"namespace": ROLLUP_DAY_LOCK_NAMESPACE, "day": day_number},
    )


def is_day_retained(session: Session, day_start: datetime) -> bool:
    """True once retention has rolled up the day and may be deleting its spots."""

    return session.get(SpotRetentionDay, floor_to_day(day_start)) is not None


def run_hourly_aggregation(
    session: Session,
    *,
    bucket_start: datetime,
) -> AggregationCounts:
    start_time = floor_to_hour(bucket_start)
    end_time = start_time + timedelta(hours=1)

    band_result = session.execute(
        build_hourly_band_aggregation_query(
            start_time=start_time,
            end_time=end_time,
        )
    )
    band_rows = [dict(row) for row in band_result.mappings().all()]
    upsert_band_rollups(
        session,
        model=AnalyticsBandHourly,
        rows=band_rows,
    )

    station_count = 0
    for direction in ("sender", "receiver"):
        station_result = session.execute(
            build_hourly_station_aggregation_query(
                start_time=start_time,
                end_time=end_time,
                direction=direction,
            )
        )
        station_rows = [dict(row) for row in station_result.mappings().all()]
        upsert_station_rollups(
            session,
            model=AnalyticsStationHourly,
            rows=station_rows,
            direction=direction,
        )
        station_count += len(station_rows)

    refresh_station_top(session, resolution="hour", bucket_start=start_time)

    return _bucket_counts(band_rows, station_count)


def run_daily_aggregation(
    session: Session,
    *,
    bucket_start: datetime,
) -> AggregationCounts:
    start_time = floor_to_day(bucket_start)
    end_time = start_time + timedelta(days=1)

    band_result = session.execute(
        build_daily_band_aggregation_query(
            start_time=start_time,
            end_time=end_time,
        )
    )
    band_rows = [dict(row) for row in band_result.mappings().all()]
    upsert_band_rollups(
        session,
        model=AnalyticsBandDaily,
        rows=band_rows,
    )

    station_count = 0
    for direction in ("sender", "receiver"):
        station_result = session.execute(
            build_daily_station_aggregation_query(
                start_time=start_time,
                end_time=end_time,
                direction=direction,
            )
        )
        station_rows = [dict(row) for row in station_result.mappings().all()]
        upsert_station_rollups(
            session,
            model=AnalyticsStationDaily,
            rows=station_rows,
            direction=direction,
        )
        station_count += len(station_rows)

    refresh_station_top(session, resolution="day", bucket_start=start_time)

    return _bucket_counts(band_rows, station_count)


HOURS_PER_DAY = 24


def run_daily_aggregation_from_hourly(
    session: Session,
    *,
    bucket_start: datetime,
) -> AggregationCounts:
    """Build a daily rollup from 24 hourly rollup buckets, falling back to raw spots (#128).

    When all 24 hourly buckets exist in ``analytics_band_hourly``, daily band
    and station rollups are computed by aggregating the hourly tables rather
    than rescanning millions of raw spots. If any hour is missing, this falls
    back transparently to ``run_daily_aggregation`` so partial days are never
    undercounted.
    """

    start_time = floor_to_day(bucket_start)
    end_time = start_time + timedelta(days=1)

    if count_hourly_band_buckets(session, start_time=start_time, end_time=end_time) < HOURS_PER_DAY:
        return run_daily_aggregation(session, bucket_start=start_time)

    band_result = session.execute(
        build_daily_band_from_hourly_query(
            start_time=start_time,
            end_time=end_time,
        )
    )
    band_rows = [dict(row) for row in band_result.mappings().all()]
    upsert_band_rollups(
        session,
        model=AnalyticsBandDaily,
        rows=band_rows,
    )

    station_count = 0
    for direction in ("sender", "receiver"):
        station_result = session.execute(
            build_daily_station_from_hourly_query(
                start_time=start_time,
                end_time=end_time,
                direction=direction,
            )
        )
        station_rows = [dict(row) for row in station_result.mappings().all()]
        upsert_station_rollups(
            session,
            model=AnalyticsStationDaily,
            rows=station_rows,
            direction=direction,
        )
        station_count += len(station_rows)

    refresh_station_top(session, resolution="day", bucket_start=start_time)

    return _bucket_counts(band_rows, station_count)


def run_hourly_backfill(
    session: Session,
    *,
    start_time: datetime,
    end_time: datetime,
) -> AggregationCounts:
    counts = AggregationCounts()
    current_bucket = floor_to_hour(start_time)
    final_bucket = floor_to_hour(end_time)

    while current_bucket < final_bucket:
        counts.add(
            run_hourly_aggregation(
                session,
                bucket_start=current_bucket,
            )
        )
        current_bucket += timedelta(hours=1)

    return counts


def run_daily_backfill(
    session: Session,
    *,
    start_time: datetime,
    end_time: datetime,
) -> AggregationCounts:
    counts = AggregationCounts()
    current_bucket = floor_to_day(start_time)
    final_bucket = floor_to_day(end_time)

    while current_bucket < final_bucket:
        counts.add(
            run_daily_aggregation(
                session,
                bucket_start=current_bucket,
            )
        )
        current_bucket += timedelta(days=1)

    return counts


def live_hours_between(session: Session, start: datetime, end: datetime) -> set[datetime]:
    """Hours in [start, end) whose rollups the worker wrote from memory (#110)."""

    return set(
        session.scalars(
            select(AnalyticsLiveHour.bucket_start).where(
                AnalyticsLiveHour.bucket_start >= start,
                AnalyticsLiveHour.bucket_start < end,
            )
        )
    )


def run_hourly_incremental_refresh(
    session: Session,
    *,
    now: datetime,
    lookback_hours: int = 2,
    covered_live: Callable[[datetime], bool] | None = None,
) -> AggregationCounts:
    """Roll up the last ``lookback_hours`` completed hours from raw spots.

    This is the fallback for hours the worker did not count from memory
    (issue #110): hours marked in ``analytics_live_hours`` are skipped, and so
    are hours ``covered_live`` says the worker will still write.
    """

    current_hour = floor_to_hour(now)
    start_time = current_hour - timedelta(hours=lookback_hours)
    written = live_hours_between(session, start_time, current_hour)

    counts = AggregationCounts()
    hour = start_time
    while hour < current_hour:
        if hour in written or (covered_live is not None and covered_live(hour)):
            counts.hours_skipped += 1
        else:
            counts.add(run_hourly_aggregation(session, bucket_start=hour))
        hour += timedelta(hours=1)
    return counts


def run_daily_incremental_refresh(
    session: Session,
    *,
    now: datetime,
    lookback_days: int = 2,
    from_hourly: bool = False,
) -> AggregationCounts:
    """Rebuild the last ``lookback_days`` completed days.

    Days already rolled up by the retention job are skipped: their raw spots
    may be partly or fully deleted, and recomputing would overwrite the
    retention rollups with lower counts. This is what lets the raw-spot
    retention window be shorter than the refresh lookback.

    When ``from_hourly`` is enabled (#128), days with 24 complete hourly
    buckets are rolled up from ``analytics_*_hourly`` instead of raw spots.
    """

    counts = AggregationCounts()
    current_day = floor_to_day(now)
    day = current_day - timedelta(days=lookback_days)
    aggregator = run_daily_aggregation_from_hourly if from_hourly else run_daily_aggregation

    while day < current_day:
        lock_rollup_day(session, day)
        if is_day_retained(session, day):
            counts.days_skipped += 1
        else:
            counts.add(aggregator(session, bucket_start=day))
        day += timedelta(days=1)

    return counts
