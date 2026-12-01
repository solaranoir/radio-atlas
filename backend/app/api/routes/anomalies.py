import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.analytics.anomalies.sources import SourceKind, source_spec
from app.api.dependencies import get_db
from app.api.errors import APIError
from app.api.routes.observations import ObservationResponse
from app.api.routes.solar_conditions import SolarConditionResponse
from app.api.validation import validate_time_range
from app.infrastructure.database.models import AnomalyEvent
from app.repositories.anomalies import (
    get_anomaly,
    list_anomalies,
    list_source_solar_conditions,
    list_source_spots,
    retained_since,
)

router = APIRouter(
    prefix="/anomalies",
    tags=["anomalies"],
)

AnomalyTypeParam = Literal["propagation", "station", "solar"]
SeverityParam = Literal["info", "minor", "major", "critical"]

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {
        "description": "Request validation error",
        "content": {
            "application/json": {
                "example": {
                    "error": {
                        "code": "validation_error",
                        "message": "Request validation failed",
                        "details": [
                            {
                                "type": "literal_error",
                                "loc": ["query", "severity", 0],
                                "msg": "Input should be 'info', 'minor', 'major' or 'critical'",
                            }
                        ],
                    }
                }
            }
        },
    },
    500: {
        "description": "Response validation error",
        "content": {
            "application/json": {
                "example": {
                    "error": {
                        "code": "response_validation_error",
                        "message": "Response validation failed",
                    }
                }
            }
        },
    },
}
_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {
        "description": "Anomaly not found",
        "content": {
            "application/json": {
                "example": {
                    "error": {
                        "code": "anomaly_not_found",
                        "message": "Anomaly not found",
                    }
                }
            }
        },
    },
}
_INVALID_RANGE: dict[int | str, dict[str, Any]] = {
    400: {
        "description": "Invalid time range",
        "content": {
            "application/json": {
                "example": {
                    "error": {
                        "code": "invalid_time_range",
                        "message": "start_time must be before or equal to end_time",
                        "details": None,
                    }
                }
            }
        },
    },
}

_EXAMPLE_ID = "6f1c0a52-8d3e-5b7a-9c41-2e8f0d6b3a17"


class SourceObservationsLink(BaseModel):
    kind: SourceKind
    href: str
    start_time: datetime
    end_time: datetime
    filters: dict[str, str]
    retained: bool


class AnomalyResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": _EXAMPLE_ID,
                "anomaly_type": "propagation",
                "subtype": None,
                "severity": "major",
                "score": 0.71,
                "resolution": "hour",
                "bucket_start": "2026-11-20T14:00:00Z",
                "bucket_end": "2026-11-20T15:00:00Z",
                "dimension_type": "band",
                "dimension_key": "band=10m|mode=FT8",
                "primary_metric": "observation_count",
                "direction": "high",
                "robust_z": 5.8,
                "detector_version": "composite-v1.3f9a2c41",
                "baseline_version": "seasonal-mad-v1.8b7e1d20",
                "evidence": {
                    "explanation": (
                        "observation_count is 2,410 against an expected 380 "
                        "(robust z 5.8), above the expected range."
                    ),
                    "agreeing_signals": 3,
                    "signals": [],
                    "excluded": [],
                },
                "source_observations": {
                    "kind": "spots",
                    "href": f"/api/v1/anomalies/{_EXAMPLE_ID}/observations",
                    "start_time": "2026-11-20T14:00:00Z",
                    "end_time": "2026-11-20T15:00:00Z",
                    "filters": {"band": "10m", "mode": "FT8"},
                    "retained": True,
                },
            }
        },
    )

    id: uuid.UUID
    anomaly_type: str
    subtype: str | None
    severity: str
    score: float
    resolution: str
    bucket_start: datetime
    bucket_end: datetime
    dimension_type: str
    dimension_key: str
    primary_metric: str
    direction: str
    robust_z: float | None
    detector_version: str
    baseline_version: str
    evidence: dict[str, Any]
    source_observations: SourceObservationsLink


class AnomalyObservationsResponse(BaseModel):
    anomaly_id: uuid.UUID
    kind: SourceKind
    start_time: datetime
    end_time: datetime
    filters: dict[str, str]
    retained: bool
    spots: list[ObservationResponse]
    solar_conditions: list[SolarConditionResponse]


def _to_response(event: AnomalyEvent, retained_from: dict[str, datetime | None]) -> AnomalyResponse:
    spec = source_spec(event)
    oldest = retained_from[spec.kind]
    return AnomalyResponse(
        id=event.id,
        anomaly_type=event.anomaly_type,
        subtype=event.subtype,
        severity=event.severity,
        score=event.score,
        resolution=event.resolution,
        bucket_start=event.bucket_start,
        bucket_end=event.bucket_end,
        dimension_type=event.dimension_type,
        dimension_key=event.dimension_key,
        primary_metric=event.primary_metric,
        direction=event.direction,
        robust_z=event.robust_z,
        detector_version=event.detector_version,
        baseline_version=event.baseline_version,
        evidence=event.evidence,
        source_observations=SourceObservationsLink(
            kind=spec.kind,
            href=f"/api/v1/anomalies/{event.id}/observations",
            start_time=spec.start_time,
            end_time=spec.end_time,
            filters=spec.filters,
            retained=oldest is not None and oldest <= spec.start_time,
        ),
    )


def _retention(session: Session, events: list[AnomalyEvent]) -> dict[str, datetime | None]:
    kinds = {source_spec(event).kind for event in events}
    return {kind: retained_since(session, kind) for kind in kinds}


def _require(session: Session, anomaly_id: uuid.UUID) -> AnomalyEvent:
    event = get_anomaly(session, anomaly_id)
    if event is None:
        raise APIError(status_code=404, code="anomaly_not_found", message="Anomaly not found")
    return event


AnomalyIdPath = Annotated[
    uuid.UUID,
    Path(description="Anomaly ID (a deterministic UUID).", examples=[_EXAMPLE_ID]),
]


@router.get(
    "",
    response_model=list[AnomalyResponse],
    summary="List detected anomalies",
    description=(
        "Returns stored anomaly events, newest first, from the current detector version. "
        "Filter by type, severity and date range. An event matches the date range when "
        "its bucket overlaps it. Each event includes its evidence and a link to the "
        "source observations it was scored from."
    ),
    responses={**_INVALID_RANGE, **_ERROR_RESPONSES},
)
def get_anomalies(
    session: Annotated[Session, Depends(get_db)],
    anomaly_type: Annotated[
        list[AnomalyTypeParam] | None,
        Query(
            description="Filter by anomaly type. Repeat to match several types.",
            examples=[["propagation"]],
        ),
    ] = None,
    severity: Annotated[
        list[SeverityParam] | None,
        Query(
            description="Filter by exact severity. Repeat to match several severities.",
            examples=[["major", "critical"]],
        ),
    ] = None,
    min_severity: Annotated[
        SeverityParam | None,
        Query(
            description=(
                "Return events at or above this severity (info < minor < major < critical)."
            ),
            examples=["minor"],
        ),
    ] = None,
    resolution: Annotated[
        Literal["hour", "day"] | None,
        Query(description="Filter by bucket resolution.", examples=["hour"]),
    ] = None,
    start_time: Annotated[
        datetime | None,
        Query(
            description=(
                "Return events whose bucket ends after this UTC timestamp. Use ISO 8601 format."
            ),
            examples=["2026-11-20T00:00:00Z"],
        ),
    ] = None,
    end_time: Annotated[
        datetime | None,
        Query(
            description=(
                "Return events whose bucket starts at or before this UTC timestamp. "
                "Use ISO 8601 format."
            ),
            examples=["2026-11-21T00:00:00Z"],
        ),
    ] = None,
    detector_version: Annotated[
        str | None,
        Query(
            description=(
                "Detector version to read. Defaults to the current version, so events from "
                "earlier thresholds are not mixed in."
            ),
            examples=[DEFAULT_SCORING_CONFIG.version],
        ),
    ] = None,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=500,
            description="Maximum number of anomalies to return. Must be between 1 and 500.",
            examples=[100],
        ),
    ] = 100,
    offset: Annotated[
        int,
        Query(
            ge=0,
            description="Number of anomalies to skip. Use with limit for pagination.",
            examples=[0],
        ),
    ] = 0,
) -> list[AnomalyResponse]:
    validate_time_range(start_time, end_time)

    events = list_anomalies(
        session,
        detector_version=detector_version or DEFAULT_SCORING_CONFIG.version,
        anomaly_types=anomaly_type or (),
        severities=severity or (),
        min_severity=min_severity,
        resolution=resolution,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )
    retained_from = _retention(session, events)
    return [_to_response(event, retained_from) for event in events]


@router.get(
    "/{anomaly_id}",
    response_model=AnomalyResponse,
    summary="Get one anomaly",
    description="Returns one stored anomaly event with its evidence and source link.",
    responses={**_NOT_FOUND, **_ERROR_RESPONSES},
)
def get_anomaly_by_id(
    session: Annotated[Session, Depends(get_db)],
    anomaly_id: AnomalyIdPath,
) -> AnomalyResponse:
    event = _require(session, anomaly_id)
    return _to_response(event, _retention(session, [event]))


@router.get(
    "/{anomaly_id}/observations",
    response_model=AnomalyObservationsResponse,
    summary="List an anomaly's source observations",
    description=(
        "Returns the raw observations the anomaly was scored from, oldest first: PSK "
        "Reporter spots for propagation and station events, or NOAA solar conditions "
        "for solar events. Raw spots are only kept for the retention window. When "
        "`retained` is false the list may be empty or partial, and the stored evidence "
        "is the record of the event."
    ),
    responses={**_NOT_FOUND, **_ERROR_RESPONSES},
)
def get_anomaly_observations(
    session: Annotated[Session, Depends(get_db)],
    anomaly_id: AnomalyIdPath,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=500,
            description="Maximum number of observations to return. Must be between 1 and 500.",
            examples=[100],
        ),
    ] = 100,
    offset: Annotated[
        int,
        Query(
            ge=0,
            description="Number of observations to skip. Use with limit for pagination.",
            examples=[0],
        ),
    ] = 0,
) -> AnomalyObservationsResponse:
    event = _require(session, anomaly_id)
    spec = source_spec(event)
    oldest = retained_since(session, spec.kind)

    spots: list[ObservationResponse] = []
    solar_conditions: list[SolarConditionResponse] = []
    if spec.kind == "spots":
        spots = [
            ObservationResponse.model_validate(spot)
            for spot in list_source_spots(session, spec, limit=limit, offset=offset)
        ]
    else:
        solar_conditions = [
            SolarConditionResponse.model_validate(row)
            for row in list_source_solar_conditions(session, spec, limit=limit, offset=offset)
        ]

    return AnomalyObservationsResponse(
        anomaly_id=event.id,
        kind=spec.kind,
        start_time=spec.start_time,
        end_time=spec.end_time,
        filters=spec.filters,
        retained=oldest is not None and oldest <= spec.start_time,
        spots=spots,
        solar_conditions=solar_conditions,
    )
