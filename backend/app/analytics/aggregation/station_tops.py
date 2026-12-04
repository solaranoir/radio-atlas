"""Per-bucket station leaderboards (issue #124).

The statistics leaderboard ("busiest N stations over a range") used to group
every station rollup row in the range: about 576,000 rows for 24 hours and 4
million for 7 days, which took 7-75 s on the production database's 0.1 CPU and
could exhaust its memory (Story 8.3 load tests). Instead, each hourly and daily
bucket keeps its ``STATION_TOP_SIZE`` busiest callsigns, and the leaderboard
sums those.

Within one bucket the stored list is exact. Across several buckets it is exact
unless a callsign outside some bucket's top 500 would still have ranked in
the requested top N overall, which needs it to sit just below 500th in many
buckets while the leaders are far busier.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from sqlalchemy import delete, func, insert, literal, select
from sqlalchemy.orm import Session

from app.infrastructure.database.models import (
    AnalyticsBandDaily,
    AnalyticsBandHourly,
    AnalyticsStationDaily,
    AnalyticsStationHourly,
    AnalyticsStationTopDaily,
    AnalyticsStationTopHourly,
)

# Matches the statistics API's largest leaderboard ``limit``.
STATION_TOP_SIZE = 500

Resolution = Literal["hour", "day"]

StationRollupModel = type[AnalyticsStationHourly] | type[AnalyticsStationDaily]
StationTopModel = type[AnalyticsStationTopHourly] | type[AnalyticsStationTopDaily]
BandRollupModel = type[AnalyticsBandHourly] | type[AnalyticsBandDaily]


def station_top_model(resolution: Resolution) -> StationTopModel:
    return AnalyticsStationTopHourly if resolution == "hour" else AnalyticsStationTopDaily


def _station_rollup_model(resolution: Resolution) -> StationRollupModel:
    return AnalyticsStationHourly if resolution == "hour" else AnalyticsStationDaily


def _band_rollup_model(resolution: Resolution) -> BandRollupModel:
    return AnalyticsBandHourly if resolution == "hour" else AnalyticsBandDaily


def refresh_station_top(
    session: Session, *, resolution: Resolution, bucket_start: datetime
) -> None:
    """Rebuild one bucket's leaderboard from its station rollups.

    Sender and receiver observations count together, as in the statistics
    leaderboard. Ties break by callsign.
    """

    rollup = _station_rollup_model(resolution)
    top = station_top_model(resolution)
    total = func.sum(rollup.observation_count)
    busiest = (
        select(literal(bucket_start).label("bucket_start"), rollup.callsign, total)
        .where(rollup.bucket_start == bucket_start)
        .group_by(rollup.callsign)
        .order_by(total.desc(), rollup.callsign)
        .limit(STATION_TOP_SIZE)
    )
    session.execute(delete(top).where(top.bucket_start == bucket_start))
    session.execute(
        insert(top).from_select(["bucket_start", "callsign", "observation_count"], busiest)
    )


def missing_station_top_buckets(
    session: Session, *, resolution: Resolution, limit: int
) -> list[datetime]:
    """Rolled-up buckets that have no leaderboard yet, newest first.

    Band rollups list the buckets cheaply (one row per band and mode). A bucket
    with band rollups always has station rollups, since both come from the same
    spots.
    """

    top = station_top_model(resolution)
    band = _band_rollup_model(resolution)
    stored = select(top.bucket_start).where(top.bucket_start == band.bucket_start).exists()
    query = (
        select(band.bucket_start)
        .where(~stored)
        .group_by(band.bucket_start)
        .order_by(band.bucket_start.desc())
        .limit(limit)
    )
    return list(session.scalars(query))


def backfill_station_tops(session: Session, *, max_hourly: int, max_daily: int) -> dict[str, int]:
    """Build leaderboards for up to the given number of missing buckets.

    Newest buckets first, so the dashboard's recent ranges are complete after
    the first run. Each bucket is committed on its own, so an interrupted
    backfill keeps its progress.
    """

    counts = {"hourly_buckets": 0, "daily_buckets": 0}
    plan: tuple[tuple[Resolution, int, str], ...] = (
        ("day", max_daily, "daily_buckets"),
        ("hour", max_hourly, "hourly_buckets"),
    )
    for resolution, limit, key in plan:
        for bucket_start in missing_station_top_buckets(
            session, resolution=resolution, limit=limit
        ):
            refresh_station_top(session, resolution=resolution, bucket_start=bucket_start)
            session.commit()
            counts[key] += 1
    return counts
