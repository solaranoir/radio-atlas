"""Prometheus /metrics exposition and bounded frontend RUM ingestion routes (Story 2.2)."""

from __future__ import annotations

import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Response, status
from pydantic import BaseModel, Field, model_validator

from app.api.errors import APIError
from app.config import Settings, get_settings
from app.observability.metrics import (
    FrontendApiGroup,
    FrontendMetricSample,
    FrontendView,
    WebVitalMsName,
    record_frontend_sample,
    render_prometheus_metrics,
)

metrics_router = APIRouter(tags=["observability"])
observability_router = APIRouter(prefix="/observability", tags=["observability"])


def _verify_metrics_auth(
    settings: Settings,
    authorization: str | None,
) -> None:
    if not settings.radio_atlas_metrics_enabled:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="metrics_disabled",
            message="Metrics endpoint is disabled.",
        )
    expected_secret = settings.radio_atlas_metrics_token
    if expected_secret is None:
        return
    expected = expected_secret.get_secret_value()
    if not expected:
        return
    prefix = "Bearer "
    if not authorization or not authorization.startswith(prefix):
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="metrics_unauthorized",
            message="Valid bearer token required to scrape metrics.",
        )
    supplied = authorization[len(prefix) :]
    if not secrets.compare_digest(supplied, expected):
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="metrics_unauthorized",
            message="Valid bearer token required to scrape metrics.",
        )


@metrics_router.get("/metrics", include_in_schema=False)
def get_prometheus_metrics(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    """Expose Radio Atlas Prometheus metrics in standard text exposition format."""

    _verify_metrics_auth(settings, authorization)
    payload, content_type = render_prometheus_metrics()
    return Response(content=payload, media_type=content_type)


class RumSamplePayload(BaseModel):
    kind: Literal["web_vital", "cls", "fps", "api_call"]
    view: FrontendView = "other"
    value: float = Field(ge=0.0, le=300_000.0)
    metric_name: WebVitalMsName | None = None
    endpoint_group: FrontendApiGroup | None = None
    outcome: Literal["ok", "error"] | None = None

    @model_validator(mode="after")
    def validate_kind_fields(self) -> RumSamplePayload:
        if self.kind == "web_vital" and self.metric_name is None:
            raise ValueError("metric_name is required when kind is 'web_vital'")
        if self.kind == "cls" and self.value > 10.0:
            raise ValueError("cls value must be <= 10.0")
        if self.kind == "fps" and self.value > 240.0:
            raise ValueError("fps value must be <= 240.0")
        return self


class RumBatchRequest(BaseModel):
    samples: list[RumSamplePayload] = Field(min_length=1, max_length=25)


class RumBatchResponse(BaseModel):
    accepted: int


@observability_router.post(
    "/rum",
    response_model=RumBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def ingest_frontend_rum(
    payload: RumBatchRequest,
    settings: Annotated[Settings, Depends(get_settings)],
) -> RumBatchResponse:
    """Ingest bounded frontend performance metrics (Web Vitals, FPS, client API timings)."""

    if not settings.radio_atlas_rum_enabled:
        raise APIError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="rum_disabled",
            message="Frontend performance metrics ingestion is disabled.",
        )

    for item in payload.samples:
        record_frontend_sample(
            FrontendMetricSample(
                kind=item.kind,
                view=item.view,
                value=item.value,
                metric_name=item.metric_name,
                endpoint_group=item.endpoint_group,
                outcome=item.outcome,
            )
        )

    return RumBatchResponse(accepted=len(payload.samples))
