from datetime import datetime
from typing import Literal

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.infrastructure.database.models import (
    AnalyticsBandHourly,
    AnalyticsStationHourly,
    Spot,
)

StationDirection = Literal["sender", "receiver"]


def _build_band_aggregation_query(
    *,
    start_time: datetime,
    end_time: datetime,
    bucket_resolution: str,
) -> Select[tuple[object, ...]]:
    bucket_start = func.date_trunc(
        bucket_resolution,
        Spot.observed_at,
    ).label("bucket_start")

    return (
        select(
            bucket_start,
            Spot.band,
            Spot.mode,
            func.count(Spot.id).label("observation_count"),
            func.count(func.distinct(Spot.sender_callsign)).label("unique_sender_count"),
            func.count(func.distinct(Spot.receiver_callsign)).label("unique_receiver_count"),
            func.count(Spot.snr_db).label("snr_sample_count"),
            func.min(Spot.snr_db).label("snr_min_db"),
            func.max(Spot.snr_db).label("snr_max_db"),
            func.avg(Spot.snr_db).label("snr_avg_db"),
        )
        .where(
            Spot.observed_at >= start_time,
            Spot.observed_at < end_time,
            Spot.band.is_not(None),
        )
        .group_by(
            bucket_start,
            Spot.band,
            Spot.mode,
        )
        .order_by(
            bucket_start,
            Spot.band,
            Spot.mode,
        )
    )


def _build_station_aggregation_query(
    *,
    start_time: datetime,
    end_time: datetime,
    bucket_resolution: str,
    direction: StationDirection,
) -> Select[tuple[object, ...]]:
    bucket_start = func.date_trunc(
        bucket_resolution,
        Spot.observed_at,
    ).label("bucket_start")

    if direction == "sender":
        station_id = Spot.sender_station_id
        callsign = Spot.sender_callsign
        counterparty = Spot.receiver_callsign
    else:
        station_id = Spot.receiver_station_id
        callsign = Spot.receiver_callsign
        counterparty = Spot.sender_callsign

    return (
        select(
            bucket_start,
            func.max(station_id).label("station_id"),
            callsign.label("callsign"),
            func.count(Spot.id).label("observation_count"),
            func.count(func.distinct(counterparty)).label("unique_counterparty_count"),
            func.count(Spot.snr_db).label("snr_sample_count"),
            func.min(Spot.snr_db).label("snr_min_db"),
            func.max(Spot.snr_db).label("snr_max_db"),
            func.avg(Spot.snr_db).label("snr_avg_db"),
        )
        .where(
            Spot.observed_at >= start_time,
            Spot.observed_at < end_time,
        )
        .group_by(
            bucket_start,
            callsign,
        )
        .order_by(
            bucket_start,
            callsign,
        )
    )


def build_hourly_band_aggregation_query(
    *,
    start_time: datetime,
    end_time: datetime,
) -> Select[tuple[object, ...]]:
    return _build_band_aggregation_query(
        start_time=start_time,
        end_time=end_time,
        bucket_resolution="hour",
    )


def build_daily_band_aggregation_query(
    *,
    start_time: datetime,
    end_time: datetime,
) -> Select[tuple[object, ...]]:
    return _build_band_aggregation_query(
        start_time=start_time,
        end_time=end_time,
        bucket_resolution="day",
    )


def build_hourly_station_aggregation_query(
    *,
    start_time: datetime,
    end_time: datetime,
    direction: StationDirection,
) -> Select[tuple[object, ...]]:
    return _build_station_aggregation_query(
        start_time=start_time,
        end_time=end_time,
        bucket_resolution="hour",
        direction=direction,
    )


def build_daily_station_aggregation_query(
    *,
    start_time: datetime,
    end_time: datetime,
    direction: StationDirection,
) -> Select[tuple[object, ...]]:
    return _build_station_aggregation_query(
        start_time=start_time,
        end_time=end_time,
        bucket_resolution="day",
        direction=direction,
    )


def build_daily_band_from_hourly_query(
    *,
    start_time: datetime,
    end_time: datetime,
) -> Select[tuple[object, ...]]:
    """Roll up 24 completed hourly band buckets into a daily band bucket (#128).

    Observation counts, SNR sample counts, min/max SNR, and sample-weighted
    mean SNR are exact. Distinct sender/receiver counts are bounded from below
    by the peak hourly distinct count because callsign sets are not stored on
    hourly rollups.
    """

    bucket_start = func.date_trunc("day", AnalyticsBandHourly.bucket_start).label("bucket_start")
    total_snr_samples = func.sum(AnalyticsBandHourly.snr_sample_count)
    weighted_snr_sum = func.sum(
        AnalyticsBandHourly.snr_avg_db * AnalyticsBandHourly.snr_sample_count
    )

    return (
        select(
            bucket_start,
            AnalyticsBandHourly.band,
            AnalyticsBandHourly.mode,
            func.sum(AnalyticsBandHourly.observation_count).label("observation_count"),
            func.max(AnalyticsBandHourly.unique_sender_count).label("unique_sender_count"),
            func.max(AnalyticsBandHourly.unique_receiver_count).label("unique_receiver_count"),
            total_snr_samples.label("snr_sample_count"),
            func.min(AnalyticsBandHourly.snr_min_db).label("snr_min_db"),
            func.max(AnalyticsBandHourly.snr_max_db).label("snr_max_db"),
            (weighted_snr_sum / func.nullif(total_snr_samples, 0)).label("snr_avg_db"),
        )
        .where(
            AnalyticsBandHourly.bucket_start >= start_time,
            AnalyticsBandHourly.bucket_start < end_time,
        )
        .group_by(
            bucket_start,
            AnalyticsBandHourly.band,
            AnalyticsBandHourly.mode,
        )
        .order_by(
            bucket_start,
            AnalyticsBandHourly.band,
            AnalyticsBandHourly.mode,
        )
    )


def build_daily_station_from_hourly_query(
    *,
    start_time: datetime,
    end_time: datetime,
    direction: StationDirection,
) -> Select[tuple[object, ...]]:
    """Roll up completed hourly station buckets into a daily station bucket (#128)."""

    bucket_start = func.date_trunc("day", AnalyticsStationHourly.bucket_start).label("bucket_start")
    total_snr_samples = func.sum(AnalyticsStationHourly.snr_sample_count)
    weighted_snr_sum = func.sum(
        AnalyticsStationHourly.snr_avg_db * AnalyticsStationHourly.snr_sample_count
    )

    return (
        select(
            bucket_start,
            func.max(AnalyticsStationHourly.station_id).label("station_id"),
            AnalyticsStationHourly.callsign.label("callsign"),
            func.sum(AnalyticsStationHourly.observation_count).label("observation_count"),
            func.max(AnalyticsStationHourly.unique_counterparty_count).label(
                "unique_counterparty_count"
            ),
            total_snr_samples.label("snr_sample_count"),
            func.min(AnalyticsStationHourly.snr_min_db).label("snr_min_db"),
            func.max(AnalyticsStationHourly.snr_max_db).label("snr_max_db"),
            (weighted_snr_sum / func.nullif(total_snr_samples, 0)).label("snr_avg_db"),
        )
        .where(
            AnalyticsStationHourly.direction == direction,
            AnalyticsStationHourly.bucket_start >= start_time,
            AnalyticsStationHourly.bucket_start < end_time,
        )
        .group_by(
            bucket_start,
            AnalyticsStationHourly.callsign,
        )
        .order_by(
            bucket_start,
            AnalyticsStationHourly.callsign,
        )
    )


def count_hourly_band_buckets(
    session: Session,
    *,
    start_time: datetime,
    end_time: datetime,
) -> int:
    """Count distinct hourly rollup buckets available in [start_time, end_time)."""

    result = session.scalar(
        select(func.count(func.distinct(AnalyticsBandHourly.bucket_start))).where(
            AnalyticsBandHourly.bucket_start >= start_time,
            AnalyticsBandHourly.bucket_start < end_time,
        )
    )
    return int(result or 0)
