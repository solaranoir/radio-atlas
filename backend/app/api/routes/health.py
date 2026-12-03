from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.health import (
    HealthStatus,
    noaa_health,
    psk_reporter_health,
)
from app.logging.logger import get_logger
from app.replay.monitoring import replay_monitor
from app.replay.session.persistence import count_replay_sessions

logger = get_logger(__name__)

# A session updated this recently is in use (streams update it every second).
REPLAY_ACTIVE_SESSION_SECONDS = 5 * 60

router = APIRouter(
    prefix="/health",
    tags=["health"],
)


class ProviderHealthResponse(BaseModel):
    provider: str
    status: HealthStatus
    last_success_at: datetime | None
    last_failure_at: datetime | None
    last_error: str | None


class ApplicationHealthResponse(BaseModel):
    status: HealthStatus
    providers: list[ProviderHealthResponse]


def _provider_response(
    health: object,
) -> ProviderHealthResponse:
    return ProviderHealthResponse.model_validate(
        health,
        from_attributes=True,
    )


@router.get(
    "",
    response_model=ApplicationHealthResponse,
)
def get_health() -> ApplicationHealthResponse:
    providers = [
        _provider_response(noaa_health),
        _provider_response(psk_reporter_health),
    ]

    if any(provider.status is HealthStatus.UNHEALTHY for provider in providers):
        status = HealthStatus.UNHEALTHY

    elif all(provider.status is HealthStatus.HEALTHY for provider in providers):
        status = HealthStatus.HEALTHY

    else:
        status = HealthStatus.UNKNOWN

    return ApplicationHealthResponse(
        status=status,
        providers=providers,
    )


@router.get(
    "/noaa",
    response_model=ProviderHealthResponse,
)
def get_noaa_health() -> ProviderHealthResponse:
    return _provider_response(noaa_health)


@router.get(
    "/psk-reporter",
    response_model=ProviderHealthResponse,
)
def get_psk_reporter_health() -> ProviderHealthResponse:
    return _provider_response(psk_reporter_health)


class ReplaySessionCountsResponse(BaseModel):
    total: int
    by_state: dict[str, int]
    active: int
    active_window_seconds: int


class ReplayFrameStatsResponse(BaseModel):
    count: int
    observations: int
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    latency_max_ms: float | None


class ReplayErrorStatsResponse(BaseModel):
    requests: int
    streams_opened: int
    client_errors: int
    server_errors: int
    stream_errors: int
    error_rate: float | None


class ReplayHealthResponse(BaseModel):
    status: HealthStatus
    reasons: list[str]
    checked_at: datetime
    window_seconds: int
    open_streams: int
    sessions: ReplaySessionCountsResponse | None
    frames: ReplayFrameStatsResponse
    errors: ReplayErrorStatsResponse


@router.get(
    "/replay",
    response_model=ReplayHealthResponse,
    responses={503: {"model": ReplayHealthResponse, "description": "Replay is unhealthy"}},
)
def get_replay_health(
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> ReplayHealthResponse:
    """Replay health: open streams, stored sessions, frame latency and error rates.

    Returns 503 when unhealthy, so an uptime monitor can alert on it.
    """

    now = datetime.now(UTC)
    snapshot = replay_monitor.check_and_alert()
    reasons = list(snapshot.reasons)
    sessions: ReplaySessionCountsResponse | None
    try:
        by_state, active = count_replay_sessions(
            db, updated_since=now - timedelta(seconds=REPLAY_ACTIVE_SESSION_SECONDS)
        )
        sessions = ReplaySessionCountsResponse(
            total=sum(by_state.values()),
            by_state=by_state,
            active=active,
            active_window_seconds=REPLAY_ACTIVE_SESSION_SECONDS,
        )
    except Exception:
        logger.error(
            "Replay health could not read sessions",
            extra={"operation": "replay_monitoring"},
            exc_info=True,
        )
        sessions = None
        reasons.append("replay sessions could not be read from the database")

    healthy = not reasons
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReplayHealthResponse(
        status=HealthStatus.HEALTHY if healthy else HealthStatus.UNHEALTHY,
        reasons=reasons,
        checked_at=now,
        window_seconds=snapshot.window_seconds,
        open_streams=snapshot.open_streams,
        sessions=sessions,
        frames=ReplayFrameStatsResponse(
            count=snapshot.frames.count,
            observations=snapshot.frames.observations,
            latency_p50_ms=snapshot.frames.p50_ms,
            latency_p95_ms=snapshot.frames.p95_ms,
            latency_max_ms=snapshot.frames.max_ms,
        ),
        errors=ReplayErrorStatsResponse(**vars(snapshot.errors)),
    )
