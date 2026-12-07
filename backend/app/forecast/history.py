"""Loading a forecast model's inputs from the Phase 3 rollups (Story 5.1)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.forecast.inputs import ForecastInputs, SolarReading
from app.forecast.models import BandTarget, StationTarget
from app.forecast.outcomes import HourlyActivity
from app.infrastructure.database.models import (
    AnalyticsBandHourly,
    AnalyticsStationHourly,
    SolarCondition,
)

SOLAR_TYPES = ("kp_index", "solar_flux")


def load_inputs(
    session: Session,
    target: BandTarget | StationTarget,
    history_start: datetime,
    data_through: datetime,
) -> ForecastInputs:
    """The target's hourly rollups and solar readings in ``[history_start, data_through)``."""

    activity: list[HourlyActivity]
    if isinstance(target, BandTarget):
        band_rows = session.execute(
            select(
                AnalyticsBandHourly.bucket_start,
                AnalyticsBandHourly.observation_count,
                AnalyticsBandHourly.unique_sender_count,
            )
            .where(
                AnalyticsBandHourly.band == target.band,
                AnalyticsBandHourly.mode == target.mode,
                AnalyticsBandHourly.bucket_start >= history_start,
                AnalyticsBandHourly.bucket_start < data_through,
            )
            .order_by(AnalyticsBandHourly.bucket_start)
        ).all()
        activity = [
            HourlyActivity(start, reports, senders) for start, reports, senders in band_rows
        ]
        first = session.scalar(select(func.min(AnalyticsBandHourly.bucket_start)))
    else:
        station_rows = session.execute(
            select(
                AnalyticsStationHourly.bucket_start,
                AnalyticsStationHourly.observation_count,
                AnalyticsStationHourly.unique_counterparty_count,
            )
            .where(
                AnalyticsStationHourly.callsign == target.callsign,
                AnalyticsStationHourly.direction == target.direction,
                AnalyticsStationHourly.bucket_start >= history_start,
                AnalyticsStationHourly.bucket_start < data_through,
            )
            .order_by(AnalyticsStationHourly.bucket_start)
        ).all()
        activity = [HourlyActivity(start, reports, other) for start, reports, other in station_rows]
        first = session.scalar(select(func.min(AnalyticsStationHourly.bucket_start)))
    solar = session.execute(
        select(SolarCondition.observed_at, SolarCondition.observation_type, SolarCondition.value)
        .where(
            SolarCondition.observation_type.in_(SOLAR_TYPES),
            SolarCondition.observed_at >= history_start,
            SolarCondition.observed_at < data_through,
            SolarCondition.value.is_not(None),
        )
        .order_by(SolarCondition.observed_at)
    ).all()
    # 20m FT8 is never silent while ingestion runs: an hour with no rollup
    # for any band was an outage, not a quiet hour.
    collected = session.scalars(
        select(AnalyticsBandHourly.bucket_start)
        .where(
            AnalyticsBandHourly.bucket_start >= history_start,
            AnalyticsBandHourly.bucket_start < data_through,
        )
        .distinct()
    ).all()
    return ForecastInputs(
        target=target,
        history_start=history_start,
        data_through=data_through,
        activity=activity,
        solar=[SolarReading(at, kind, float(value)) for at, kind, value in solar],
        ingestion_start=first,
        collected=frozenset(collected),
    )


def active_bands(session: Session, since: datetime) -> list[tuple[str, str]]:
    """Band and mode pairs with rollups since ``since``: the ones worth forecasting."""

    rows = session.execute(
        select(AnalyticsBandHourly.band, AnalyticsBandHourly.mode)
        .where(AnalyticsBandHourly.bucket_start >= since)
        .distinct()
        .order_by(AnalyticsBandHourly.band, AnalyticsBandHourly.mode)
    ).all()
    return [(band, mode) for band, mode in rows]
