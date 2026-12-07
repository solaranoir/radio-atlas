from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.guard.usage import (
    BASELINE_DAYS,
    BUDGET_WARNING_SHARE,
    Usage,
    load_usage,
    spikes,
)
from app.api.dependencies import get_db
from app.config import Settings, get_settings
from app.health import (
    HealthStatus,
    noaa_health,
    psk_reporter_health,
)
from app.infrastructure.database.models import AISpendDay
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


# AI usage and cost (Phase 4 Story 10.2)


class AIBudgetResponse(BaseModel):
    day: date
    budget_usd: Decimal
    spent_usd: Decimal
    remaining_usd: Decimal
    used_share: float
    # Model attempts charged today, and attempts the budget refused.
    attempts: int
    refused: int


class AIUsageResponse(BaseModel):
    name: str
    requests: int
    failures: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal


class AIDayResponse(BaseModel):
    day: date
    spent_usd: Decimal
    requests: int


class AIHealthResponse(BaseModel):
    # ok, warning (80% of budget or a usage spike), exhausted (the budget
    # refused a call today), or disabled (QSO Stories are off).
    status: Literal["ok", "warning", "exhausted", "disabled"]
    stories_enabled: bool
    provider: str
    model: str
    budget: AIBudgetResponse
    # Today, per feature (request purpose) and per AI endpoint.
    features: list[AIUsageResponse]
    endpoints: list[AIUsageResponse]
    # Oldest first, today included.
    last_7_days: list[AIDayResponse]
    alerts: list[str]


def _usage(rows: list[Usage]) -> list[AIUsageResponse]:
    return [
        AIUsageResponse(
            name=row.name,
            requests=row.requests,
            failures=row.failures,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            cost_usd=row.cost_usd,
        )
        for row in rows
    ]


@router.get("/ai", response_model=AIHealthResponse)
def get_ai_health(
    session: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AIHealthResponse:
    """Today's AI spend against the daily budget, usage per feature and endpoint, and alerts."""

    today = datetime.now(UTC).date()
    first = today - timedelta(days=BASELINE_DAYS)
    spend = {
        row.day: row
        for row in session.scalars(select(AISpendDay).where(AISpendDay.day >= first)).all()
    }
    usage = load_usage(session, first, today)
    budget = settings.radio_atlas_ai_daily_budget_usd
    current = spend.get(today)
    spent = current.spent_usd if current else Decimal(0)
    refused = current.refused_count if current else 0
    used = float(spent / budget) if budget else 0.0

    alerts = [f"Usage spike: {name}" for name in spikes(usage, today)]
    if budget and spent >= BUDGET_WARNING_SHARE * budget:
        alerts.insert(0, f"Spend is {used:.0%} of the daily budget")
    if refused:
        alerts.insert(0, f"The budget refused {refused} call(s) today")

    status: Literal["ok", "warning", "exhausted", "disabled"]
    if refused:
        status = "exhausted"
    elif alerts:
        status = "warning"
    elif not settings.radio_atlas_qso_stories_enabled:
        status = "disabled"
    else:
        status = "ok"

    days = [first + timedelta(days=n) for n in range(1, BASELINE_DAYS + 1)]
    return AIHealthResponse(
        status=status,
        stories_enabled=settings.radio_atlas_qso_stories_enabled,
        provider=settings.radio_atlas_ai_provider,
        model=settings.radio_atlas_ai_model,
        budget=AIBudgetResponse(
            day=today,
            budget_usd=budget,
            spent_usd=spent,
            remaining_usd=max(budget - spent, Decimal(0)),
            used_share=round(used, 4),
            attempts=current.attempt_count if current else 0,
            refused=refused,
        ),
        features=_usage([r for r in usage if r.day == today and r.kind == "feature"]),
        endpoints=_usage([r for r in usage if r.day == today and r.kind == "endpoint"]),
        last_7_days=[
            AIDayResponse(
                day=day,
                spent_usd=spend[day].spent_usd if day in spend else Decimal(0),
                requests=sum(r.requests for r in usage if r.day == day and r.kind == "feature"),
            )
            for day in days
        ],
        alerts=alerts,
    )
