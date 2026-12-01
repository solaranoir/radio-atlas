import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, Select, case, func, select
from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import floor_to_day
from app.analytics.anomalies.models import Severity
from app.analytics.anomalies.sources import SourceKind, SourceSpec, solar_query, spot_query
from app.infrastructure.database.models import AnomalyEvent, SolarCondition, Spot


def _severity_rank() -> ColumnElement[int]:
    return case(
        {severity.value: severity.rank for severity in Severity},
        value=AnomalyEvent.severity,
        else_=-1,
    )


def build_anomalies_query(
    *,
    detector_version: str,
    anomaly_types: Sequence[str] = (),
    severities: Sequence[str] = (),
    min_severity: str | None = None,
    resolution: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> Select[tuple[AnomalyEvent]]:
    """Newest first; an event matches the time range when its bucket overlaps it."""

    query = select(AnomalyEvent).where(AnomalyEvent.detector_version == detector_version)

    if anomaly_types:
        query = query.where(AnomalyEvent.anomaly_type.in_(anomaly_types))
    if severities:
        query = query.where(AnomalyEvent.severity.in_(severities))
    if min_severity is not None:
        query = query.where(_severity_rank() >= Severity(min_severity).rank)
    if resolution is not None:
        query = query.where(AnomalyEvent.resolution == resolution)
    if start_time is not None:
        query = query.where(AnomalyEvent.bucket_end > start_time)
    if end_time is not None:
        query = query.where(AnomalyEvent.bucket_start <= end_time)

    return (
        query.order_by(
            AnomalyEvent.bucket_start.desc(),
            _severity_rank().desc(),
            AnomalyEvent.score.desc(),
            AnomalyEvent.id,
        )
        .limit(limit)
        .offset(offset)
    )


def list_anomalies(
    session: Session,
    *,
    detector_version: str,
    anomaly_types: Sequence[str] = (),
    severities: Sequence[str] = (),
    min_severity: str | None = None,
    resolution: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[AnomalyEvent]:
    query = build_anomalies_query(
        detector_version=detector_version,
        anomaly_types=anomaly_types,
        severities=severities,
        min_severity=min_severity,
        resolution=resolution,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )
    return list(session.scalars(query).all())


def get_anomaly(session: Session, anomaly_id: uuid.UUID) -> AnomalyEvent | None:
    return session.get(AnomalyEvent, anomaly_id)


def list_source_spots(session: Session, spec: SourceSpec, *, limit: int, offset: int) -> list[Spot]:
    return list(session.scalars(spot_query(spec).limit(limit).offset(offset)).all())


def list_source_solar_conditions(
    session: Session, spec: SourceSpec, *, limit: int, offset: int
) -> list[SolarCondition]:
    return list(session.scalars(solar_query(spec).limit(limit).offset(offset)).all())


def retained_since(session: Session, kind: SourceKind) -> datetime | None:
    """Start of the oldest UTC day that still has raw rows of this kind.

    Spot retention deletes whole UTC days, so every bucket on or after this
    day still has its raw observations. ``None`` means the table is empty.
    """

    column = Spot.observed_at if kind == "spots" else SolarCondition.observed_at
    oldest = session.scalar(select(func.min(column)))
    return floor_to_day(oldest) if oldest is not None else None
