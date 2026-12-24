"""Read-only Sentinel pipeline health, history, and incident API endpoints (P2 ATLAS-104).

These endpoints strictly read persisted PostgreSQL state written by the
ingestion worker and NEVER initiate live external source probes per request.
Every current snapshot is projected through ``sentinel.apply_heartbeat_expiry``
so missed worker heartbeats surface as ``unknown`` (``heartbeat_expired``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Query
from psycopg.errors import QueryCanceled
from pydantic import BaseModel
from sentinel import (
    Availability,
    Freshness,
    InstrumentHealth,
    Integrity,
    apply_heartbeat_expiry,
    ensure_utc,
    evaluate_heartbeat,
)
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.api.errors import APIError, APIErrorResponse, ValidationErrorResponse
from app.config import Settings, get_settings
from app.infrastructure.database.models import (
    SentinelHealthEventRecord,
    SentinelHealthHourlyRecord,
)
from app.sentinel.mapper import (
    DEFAULT_HEARTBEAT_POLICY,
    SENTINEL_POLICY_VERSION,
)
from app.sentinel.repository import SentinelHealthRepository

router = APIRouter(
    prefix="/sentinel",
    tags=["sentinel"],
)

_STANDARD_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {"model": APIErrorResponse, "description": "Invalid query parameter or UTC range"},
    422: {"model": ValidationErrorResponse, "description": "Request validation failed"},
    503: {"model": APIErrorResponse, "description": "Sentinel storage unavailable or timed out"},
}

OverallSentinelStatus = Literal["healthy", "degraded", "unavailable", "unknown"]


class SentinelInstrumentStatusResponse(BaseModel):
    instrument_id: str
    source: str
    stage: str
    checked_at: datetime
    last_observation_at: datetime | None
    last_success_at: datetime | None
    availability: str
    freshness: str
    integrity: str
    attempts: int
    latency_ms: float | None
    error_code: str | None
    detail: str
    policy_version: str
    reasons: list[str]
    heartbeat_age_seconds: float
    heartbeat_expired: bool
    observation_age_seconds: float | None


class SentinelStatusCounts(BaseModel):
    total: int
    reachable: int
    unavailable: int
    unknown: int
    stale: int
    invalid: int
    expired_heartbeats: int


class SentinelStatusResponse(BaseModel):
    as_of: datetime
    policy_version: str
    collection_enabled: bool
    status: OverallSentinelStatus
    heartbeat_ttl_seconds: float
    counts: SentinelStatusCounts
    instruments: list[SentinelInstrumentStatusResponse]


class SentinelInstrumentsResponse(BaseModel):
    as_of: datetime
    policy_version: str
    total: int
    items: list[SentinelInstrumentStatusResponse]


class SentinelEventResponse(BaseModel):
    id: int
    event_key: str
    instrument_id: str
    source: str
    stage: str
    checked_at: datetime
    last_observation_at: datetime | None
    availability: str
    freshness: str
    integrity: str
    previous_availability: str | None
    previous_freshness: str | None
    previous_integrity: str | None
    error_code: str | None
    detail: str
    policy_version: str
    reasons: list[str]
    occurrences: int
    last_seen_at: datetime


class SentinelHourlyResponse(BaseModel):
    bucket_start: datetime
    instrument_id: str
    stage: str
    source: str
    checks_total: int
    reachable_count: int
    unavailable_count: int
    unknown_availability_count: int
    current_freshness_count: int
    stale_freshness_count: int
    valid_integrity_count: int
    invalid_integrity_count: int
    max_latency_ms: float | None
    last_checked_at: datetime
    policy_version: str


class SentinelHistoryResponse(BaseModel):
    as_of: datetime
    policy_version: str
    instrument_id: str
    start_time: datetime | None
    end_time: datetime | None
    limit: int
    offset: int
    has_more: bool
    events: list[SentinelEventResponse]
    hourly: list[SentinelHourlyResponse]


class SentinelIncidentsResponse(BaseModel):
    as_of: datetime
    policy_version: str
    start_time: datetime | None
    end_time: datetime | None
    limit: int
    offset: int
    has_more: bool
    items: list[SentinelEventResponse]


def _get_repository() -> SentinelHealthRepository:
    return SentinelHealthRepository()


def _get_now() -> datetime:
    return datetime.now(UTC)


def _normalize_utc_range(
    start_time: datetime | None,
    end_time: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    try:
        start_utc = (
            cast(datetime, ensure_utc(start_time, field_name="start_time"))
            if start_time is not None
            else None
        )
        end_utc = (
            cast(datetime, ensure_utc(end_time, field_name="end_time"))
            if end_time is not None
            else None
        )
    except ValueError as exc:
        raise APIError(
            status_code=400,
            code="invalid_timestamp",
            message=str(exc),
        ) from exc

    if start_utc is not None and end_utc is not None and start_utc >= end_utc:
        raise APIError(
            status_code=400,
            code="invalid_time_range",
            message="start_time must be strictly earlier than end_time for half-open [start, end)",
        )
    return start_utc, end_utc


def _project_instrument(
    health: InstrumentHealth,
    *,
    as_of: datetime,
) -> SentinelInstrumentStatusResponse:
    hb = evaluate_heartbeat(health.checked_at, DEFAULT_HEARTBEAT_POLICY, clock=lambda: as_of)
    projected = apply_heartbeat_expiry(
        health,
        DEFAULT_HEARTBEAT_POLICY,
        clock=lambda: as_of,
    )
    obs_age = (
        round((as_of - projected.last_observation_at).total_seconds(), 3)
        if projected.last_observation_at is not None
        else None
    )
    return SentinelInstrumentStatusResponse(
        instrument_id=projected.instrument_id,
        source=projected.source,
        stage=str(projected.stage),
        checked_at=projected.checked_at,
        last_observation_at=projected.last_observation_at,
        last_success_at=projected.last_success_at,
        availability=projected.availability.value,
        freshness=projected.freshness.value,
        integrity=projected.integrity.value,
        attempts=projected.attempts,
        latency_ms=projected.latency_ms,
        error_code=projected.error_code,
        detail=projected.detail,
        policy_version=projected.policy_version,
        reasons=list(projected.reasons),
        heartbeat_age_seconds=round(hb.heartbeat_age_seconds, 3),
        heartbeat_expired=hb.expired,
        observation_age_seconds=obs_age,
    )


def _derive_overall_status(
    items: list[SentinelInstrumentStatusResponse],
) -> OverallSentinelStatus:
    if not items:
        return "unknown"
    if any(i.availability == Availability.UNAVAILABLE.value for i in items):
        return "unavailable"
    if any(i.heartbeat_expired or i.availability == Availability.UNKNOWN.value for i in items):
        return "unknown"
    if any(
        i.freshness == Freshness.STALE.value or i.integrity == Integrity.INVALID.value
        for i in items
    ):
        return "degraded"
    return "healthy"


def _event_to_response(row: SentinelHealthEventRecord) -> SentinelEventResponse:
    return SentinelEventResponse(
        id=row.id,
        event_key=row.event_key,
        instrument_id=row.instrument_id,
        source=row.source,
        stage=row.stage,
        checked_at=cast(datetime, ensure_utc(row.checked_at, field_name="checked_at")),
        last_observation_at=(
            cast(datetime, ensure_utc(row.last_observation_at, field_name="last_observation_at"))
            if row.last_observation_at is not None
            else None
        ),
        availability=row.availability,
        freshness=row.freshness,
        integrity=row.integrity,
        previous_availability=row.previous_availability,
        previous_freshness=row.previous_freshness,
        previous_integrity=row.previous_integrity,
        error_code=row.error_code,
        detail=row.detail,
        policy_version=row.policy_version,
        reasons=list(row.reasons),
        occurrences=row.occurrences,
        last_seen_at=cast(datetime, ensure_utc(row.last_seen_at, field_name="last_seen_at")),
    )


def _hourly_to_response(row: SentinelHealthHourlyRecord) -> SentinelHourlyResponse:
    return SentinelHourlyResponse(
        bucket_start=cast(datetime, ensure_utc(row.bucket_start, field_name="bucket_start")),
        instrument_id=row.instrument_id,
        stage=row.stage,
        source=row.source,
        checks_total=row.checks_total,
        reachable_count=row.reachable_count,
        unavailable_count=row.unavailable_count,
        unknown_availability_count=row.unknown_availability_count,
        current_freshness_count=row.current_freshness_count,
        stale_freshness_count=row.stale_freshness_count,
        valid_integrity_count=row.valid_integrity_count,
        invalid_integrity_count=row.invalid_integrity_count,
        max_latency_ms=row.max_latency_ms,
        last_checked_at=cast(
            datetime, ensure_utc(row.last_checked_at, field_name="last_checked_at")
        ),
        policy_version=row.policy_version,
    )


def _handle_storage_error(exc: SQLAlchemyError) -> None:
    if isinstance(exc, OperationalError) and isinstance(exc.orig, QueryCanceled):
        raise exc
    raise APIError(
        status_code=503,
        code="sentinel_storage_unavailable",
        message="Sentinel health state is currently unavailable from storage.",
    ) from exc


@router.get(
    "/status",
    summary="Get overall Sentinel pipeline health status",
    description=(
        "Read-only summary of persisted Sentinel instrument health with read-time "
        "heartbeat expiry projection. Never initiates live external source probes."
    ),
    response_model=SentinelStatusResponse,
    responses=_STANDARD_RESPONSES,
)
def get_sentinel_status(
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    repo: Annotated[SentinelHealthRepository, Depends(_get_repository)],
    as_of: Annotated[datetime, Depends(_get_now)],
) -> SentinelStatusResponse:
    try:
        rows = repo.list_current(db)
    except SQLAlchemyError as exc:
        _handle_storage_error(exc)

    projected = [_project_instrument(row, as_of=as_of) for row in rows]
    counts = SentinelStatusCounts(
        total=len(projected),
        reachable=sum(1 for i in projected if i.availability == Availability.REACHABLE.value),
        unavailable=sum(1 for i in projected if i.availability == Availability.UNAVAILABLE.value),
        unknown=sum(1 for i in projected if i.availability == Availability.UNKNOWN.value),
        stale=sum(1 for i in projected if i.freshness == Freshness.STALE.value),
        invalid=sum(1 for i in projected if i.integrity == Integrity.INVALID.value),
        expired_heartbeats=sum(1 for i in projected if i.heartbeat_expired),
    )
    return SentinelStatusResponse(
        as_of=as_of,
        policy_version=SENTINEL_POLICY_VERSION,
        collection_enabled=settings.radio_atlas_sentinel_collection_enabled,
        status=_derive_overall_status(projected),
        heartbeat_ttl_seconds=DEFAULT_HEARTBEAT_POLICY.max_heartbeat_age_seconds,
        counts=counts,
        instruments=projected,
    )


@router.get(
    "/instruments",
    summary="List current Sentinel instrument health snapshots",
    description=(
        "Returns latest persisted health per (instrument_id, stage), optionally filtered "
        "by source or pipeline stage, with read-time heartbeat expiry applied."
    ),
    response_model=SentinelInstrumentsResponse,
    responses=_STANDARD_RESPONSES,
)
def list_sentinel_instruments(
    db: Annotated[Session, Depends(get_db)],
    repo: Annotated[SentinelHealthRepository, Depends(_get_repository)],
    as_of: Annotated[datetime, Depends(_get_now)],
    source: Annotated[str | None, Query(description="Filter by source name")] = None,
    stage: Annotated[str | None, Query(description="Filter by pipeline stage")] = None,
) -> SentinelInstrumentsResponse:
    try:
        rows = repo.list_current(db, source=source, stage=stage)
    except SQLAlchemyError as exc:
        _handle_storage_error(exc)

    items = [_project_instrument(row, as_of=as_of) for row in rows]
    return SentinelInstrumentsResponse(
        as_of=as_of,
        policy_version=SENTINEL_POLICY_VERSION,
        total=len(items),
        items=items,
    )


@router.get(
    "/instruments/{instrument_id}/history",
    summary="Get Sentinel transition events and hourly aggregates for an instrument",
    description=(
        "Returns paginated transition events and hourly aggregate counts for one instrument "
        "over an optional half-open UTC [start_time, end_time) interval."
    ),
    response_model=SentinelHistoryResponse,
    responses=_STANDARD_RESPONSES,
)
def get_sentinel_instrument_history(
    instrument_id: str,
    db: Annotated[Session, Depends(get_db)],
    repo: Annotated[SentinelHealthRepository, Depends(_get_repository)],
    as_of: Annotated[datetime, Depends(_get_now)],
    stage: Annotated[str | None, Query(description="Filter by pipeline stage")] = None,
    start_time: Annotated[
        datetime | None, Query(description="Inclusive UTC start timestamp")
    ] = None,
    end_time: Annotated[datetime | None, Query(description="Exclusive UTC end timestamp")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    hourly_limit: Annotated[int, Query(ge=1, le=720)] = 168,
) -> SentinelHistoryResponse:
    start_utc, end_utc = _normalize_utc_range(start_time, end_time)
    try:
        raw_events = repo.list_events(
            db,
            instrument_id=instrument_id,
            stage=stage,
            start=start_utc,
            end=end_utc,
            limit=limit + 1,
            offset=offset,
        )
        raw_hourly = repo.list_hourly(
            db,
            instrument_id=instrument_id,
            stage=stage,
            start=start_utc,
            end=end_utc,
            limit=hourly_limit,
        )
    except SQLAlchemyError as exc:
        _handle_storage_error(exc)

    has_more = len(raw_events) > limit
    page_events = raw_events[:limit]
    return SentinelHistoryResponse(
        as_of=as_of,
        policy_version=SENTINEL_POLICY_VERSION,
        instrument_id=instrument_id,
        start_time=start_utc,
        end_time=end_utc,
        limit=limit,
        offset=offset,
        has_more=has_more,
        events=[_event_to_response(row) for row in page_events],
        hourly=[_hourly_to_response(row) for row in raw_hourly],
    )


@router.get(
    "/incidents",
    summary="List paginated Sentinel non-nominal incidents",
    description=(
        "Returns paginated non-nominal transition events (outages, storage guard pauses, "
        "stale observations, invalid payloads) over an optional half-open UTC interval."
    ),
    response_model=SentinelIncidentsResponse,
    responses=_STANDARD_RESPONSES,
)
def list_sentinel_incidents(
    db: Annotated[Session, Depends(get_db)],
    repo: Annotated[SentinelHealthRepository, Depends(_get_repository)],
    as_of: Annotated[datetime, Depends(_get_now)],
    source: Annotated[str | None, Query(description="Filter by source name")] = None,
    instrument_id: Annotated[str | None, Query(description="Filter by instrument ID")] = None,
    stage: Annotated[str | None, Query(description="Filter by pipeline stage")] = None,
    start_time: Annotated[
        datetime | None, Query(description="Inclusive UTC start timestamp")
    ] = None,
    end_time: Annotated[datetime | None, Query(description="Exclusive UTC end timestamp")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SentinelIncidentsResponse:
    start_utc, end_utc = _normalize_utc_range(start_time, end_time)
    try:
        raw_events = repo.list_events(
            db,
            instrument_id=instrument_id,
            source=source,
            stage=stage,
            start=start_utc,
            end=end_utc,
            incidents_only=True,
            limit=limit + 1,
            offset=offset,
        )
    except SQLAlchemyError as exc:
        _handle_storage_error(exc)

    has_more = len(raw_events) > limit
    page_events = raw_events[:limit]
    return SentinelIncidentsResponse(
        as_of=as_of,
        policy_version=SENTINEL_POLICY_VERSION,
        start_time=start_utc,
        end_time=end_utc,
        limit=limit,
        offset=offset,
        has_more=has_more,
        items=[_event_to_response(row) for row in page_events],
    )
