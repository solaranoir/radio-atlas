"""Canonical alerting thresholds, pure evaluator, and Alertmanager webhook formatter.

Phase 5 Story 2.5 (#199; ADR-012). Keeps Python alert evaluation aligned with
``infra/observability/prometheus/alerts.yml`` so alert firing, inhibition, and
webhook delivery can be verified deterministically offline and in failure drills
(Story 2.6). Never imports ``app.ai``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

AlertSeverity = Literal["warning", "critical"]


@dataclass(frozen=True)
class AlertThresholds:
    """Authoritative threshold constants matching prometheus/alerts.yml."""

    api_error_rate_warning: float = 0.01
    api_error_rate_critical: float = 0.05
    api_min_requests: int = 20
    api_latency_p95_seconds_warning: float = 2.0
    job_consecutive_failures_warning: int = 2
    job_consecutive_failures_critical: int = 3
    ai_provider_unavailable_rate_critical: float = 0.20
    ai_min_requests_provider: int = 3
    ai_budget_ratio_warning: float = 0.80
    ai_output_rejection_rate_warning: float = 0.30
    ai_min_requests_rejection: int = 5
    frontend_lcp_p75_ms_warning: float = 4000.0
    frontend_globe_fps_p50_warning: float = 24.0


DEFAULT_THRESHOLDS = AlertThresholds()


@dataclass(frozen=True)
class ObservabilitySnapshot:
    """Point-in-time metric snapshot evaluated against ``AlertThresholds``."""

    api_up: bool = True
    api_total_requests: int = 0
    api_5xx_requests: int = 0
    api_latency_p95_seconds: float = 0.0
    storage_guard_paused: bool = False
    ingestion_failures_by_provider: dict[str, int] = field(default_factory=dict)
    job_consecutive_failures: dict[str, int] = field(default_factory=dict)
    ai_provider: str = "anthropic"
    ai_total_requests: int = 0
    ai_provider_unavailable_requests: int = 0
    ai_budget_exhausted_requests: int = 0
    ai_output_rejected_requests: int = 0
    ai_budget_ratio: float = 0.0
    frontend_lcp_p75_ms: float | None = None
    frontend_globe_fps_p50: float | None = None


@dataclass(frozen=True)
class FiredAlert:
    """Alert emitted when an ``ObservabilitySnapshot`` breaches a rule."""

    name: str
    severity: AlertSeverity
    service: str
    summary: str
    description: str
    labels: dict[str, str] = field(default_factory=dict)


def evaluate_alerts(
    snapshot: ObservabilitySnapshot,
    thresholds: AlertThresholds = DEFAULT_THRESHOLDS,
) -> list[FiredAlert]:
    """Evaluate all alerting rules with inhibition parity to alertmanager.yml."""

    alerts: list[FiredAlert] = []

    # --- API alerts (inhibited if API target is down) ------------------------
    if not snapshot.api_up:
        alerts.append(
            FiredAlert(
                name="RadioAtlasAPIDown",
                severity="critical",
                service="radio-atlas-api",
                summary="Radio Atlas API scrape target is down",
                description="API target reported unavailable.",
            )
        )
    else:
        if snapshot.api_total_requests >= thresholds.api_min_requests:
            error_rate = snapshot.api_5xx_requests / snapshot.api_total_requests
            if error_rate >= thresholds.api_error_rate_critical:
                alerts.append(
                    FiredAlert(
                        name="RadioAtlasAPIErrorRateCritical",
                        severity="critical",
                        service="radio-atlas-api",
                        summary="Radio Atlas API 5xx error rate spike exceeded 5%",
                        description=(
                            f"API 5xx rate is {error_rate:.1%} "
                            f"({snapshot.api_5xx_requests}/{snapshot.api_total_requests})."
                        ),
                    )
                )
            elif error_rate >= thresholds.api_error_rate_warning:
                alerts.append(
                    FiredAlert(
                        name="RadioAtlasAPIErrorRateWarning",
                        severity="warning",
                        service="radio-atlas-api",
                        summary="Radio Atlas API 5xx error rate exceeded 1%",
                        description=(
                            f"API 5xx rate is {error_rate:.1%} "
                            f"({snapshot.api_5xx_requests}/{snapshot.api_total_requests})."
                        ),
                    )
                )

            if snapshot.api_latency_p95_seconds >= thresholds.api_latency_p95_seconds_warning:
                alerts.append(
                    FiredAlert(
                        name="RadioAtlasAPIHighLatencyP95",
                        severity="warning",
                        service="radio-atlas-api",
                        summary="Radio Atlas API p95 latency exceeded 2 seconds",
                        description=f"API p95 latency is {snapshot.api_latency_p95_seconds:.2f}s.",
                    )
                )

    # --- Ingestion & scheduled job alerts ------------------------------------
    if snapshot.storage_guard_paused:
        alerts.append(
            FiredAlert(
                name="RadioAtlasSpotStorageGuardPaused",
                severity="critical",
                service="radio-atlas-ingestion",
                summary="SpotStorageGuard has paused raw spot writes",
                description="Database reached RADIO_ATLAS_SPOT_STORAGE_LIMIT_GB.",
            )
        )

    for provider, failures in sorted(snapshot.ingestion_failures_by_provider.items()):
        if failures > 0:
            alerts.append(
                FiredAlert(
                    name="RadioAtlasIngestionFailureSpike",
                    severity="critical",
                    service="radio-atlas-ingestion",
                    summary=f"Ingestion provider {provider} is failing",
                    description=f"Provider {provider} recorded {failures} failure(s).",
                    labels={"provider": provider},
                )
            )

    for job, streak in sorted(snapshot.job_consecutive_failures.items()):
        if streak >= thresholds.job_consecutive_failures_critical:
            alerts.append(
                FiredAlert(
                    name="RadioAtlasJobConsecutiveFailuresCritical",
                    severity="critical",
                    service="radio-atlas-ingestion",
                    summary=f"Scheduled job {job} failed 3+ times in a row",
                    description=f"Worker job {job} has {streak} consecutive failures.",
                    labels={"job": job},
                )
            )
        elif streak >= thresholds.job_consecutive_failures_warning:
            alerts.append(
                FiredAlert(
                    name="RadioAtlasJobConsecutiveFailuresWarning",
                    severity="warning",
                    service="radio-atlas-ingestion",
                    summary=f"Scheduled job {job} failed 2+ times in a row",
                    description=f"Worker job {job} has {streak} consecutive failures.",
                    labels={"job": job},
                )
            )

    # --- AI provider & budget alerts -----------------------------------------
    if snapshot.ai_total_requests >= thresholds.ai_min_requests_provider:
        unavailable_rate = snapshot.ai_provider_unavailable_requests / snapshot.ai_total_requests
        if unavailable_rate >= thresholds.ai_provider_unavailable_rate_critical:
            alerts.append(
                FiredAlert(
                    name="RadioAtlasAIProviderDegradation",
                    severity="critical",
                    service="radio-atlas-api",
                    summary=f"AI provider {snapshot.ai_provider} degradation detected",
                    description=f"Provider unavailable rate is {unavailable_rate:.1%}.",
                    labels={"provider": snapshot.ai_provider},
                )
            )

    if snapshot.ai_budget_exhausted_requests > 0:
        alerts.append(
            FiredAlert(
                name="RadioAtlasAIDailyBudgetExhausted",
                severity="critical",
                service="radio-atlas-api",
                summary=f"AI daily budget exhausted for {snapshot.ai_provider}",
                description=(f"Budget refused {snapshot.ai_budget_exhausted_requests} call(s)."),
                labels={"provider": snapshot.ai_provider},
            )
        )
    elif snapshot.ai_budget_ratio >= thresholds.ai_budget_ratio_warning:
        alerts.append(
            FiredAlert(
                name="RadioAtlasAIDailyBudgetWarning",
                severity="warning",
                service="radio-atlas-api",
                summary=f"AI daily budget utilization reached 80% for {snapshot.ai_provider}",
                description=f"Daily budget utilization is {snapshot.ai_budget_ratio:.0%}.",
                labels={"provider": snapshot.ai_provider},
            )
        )

    if snapshot.ai_total_requests >= thresholds.ai_min_requests_rejection:
        rejection_rate = snapshot.ai_output_rejected_requests / snapshot.ai_total_requests
        if rejection_rate >= thresholds.ai_output_rejection_rate_warning:
            alerts.append(
                FiredAlert(
                    name="RadioAtlasAIOutputRejectionSpike",
                    severity="warning",
                    service="radio-atlas-api",
                    summary=(
                        f"Elevated AI safety/grounding rejection rate for {snapshot.ai_provider}"
                    ),
                    description=f"Output rejection rate is {rejection_rate:.1%}.",
                    labels={"provider": snapshot.ai_provider},
                )
            )

    # --- Frontend performance alerts -----------------------------------------
    if (
        snapshot.frontend_lcp_p75_ms is not None
        and snapshot.frontend_lcp_p75_ms >= thresholds.frontend_lcp_p75_ms_warning
    ):
        alerts.append(
            FiredAlert(
                name="RadioAtlasFrontendLCPDegraded",
                severity="warning",
                service="radio-atlas-frontend",
                summary="Frontend LCP p75 exceeded 4,000 ms",
                description=f"Observed LCP p75 is {snapshot.frontend_lcp_p75_ms:.0f} ms.",
            )
        )

    if (
        snapshot.frontend_globe_fps_p50 is not None
        and snapshot.frontend_globe_fps_p50 < thresholds.frontend_globe_fps_p50_warning
    ):
        alerts.append(
            FiredAlert(
                name="RadioAtlasFrontendLowGlobeFPS",
                severity="warning",
                service="radio-atlas-frontend",
                summary="Frontend globe median FPS dropped below 24",
                description=f"Observed median globe FPS is {snapshot.frontend_globe_fps_p50:.1f}.",
            )
        )

    return alerts


def format_alertmanager_payload(
    alerts: Sequence[FiredAlert],
    *,
    receiver: str = "default-webhook",
    status: Literal["firing", "resolved"] = "firing",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build a standard Alertmanager v4 webhook JSON payload."""

    ts = (now or datetime.now(UTC)).isoformat()
    return {
        "version": "4",
        "receiver": receiver,
        "status": status,
        "alerts": [
            {
                "status": status,
                "labels": {
                    "alertname": alert.name,
                    "severity": alert.severity,
                    "service": alert.service,
                    **alert.labels,
                },
                "annotations": {
                    "summary": alert.summary,
                    "description": alert.description,
                },
                "startsAt": ts,
            }
            for alert in alerts
        ],
    }


async def deliver_alert_webhook(
    webhook_url: str,
    alerts: Sequence[FiredAlert],
    *,
    receiver: str = "default-webhook",
    status: Literal["firing", "resolved"] = "firing",
    timeout_seconds: float = 5.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """Deliver an Alertmanager-formatted JSON webhook and return the HTTP status code."""

    payload = format_alertmanager_payload(alerts, receiver=receiver, status=status)
    async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
        response = await client.post(webhook_url, json=payload)
        return response.status_code
