"""Structured deployment and rollback webhook notifications (Story 3.2, #203)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

DeploymentEventKind = Literal[
    "deploy_started",
    "deploy_succeeded",
    "deploy_failed",
    "rollback_triggered",
    "rollback_succeeded",
    "rollback_failed",
]

_SENSITIVE_KEYS = frozenset({"token", "secret", "password", "authorization", "api_key", "hook"})


def _redact(mapping: dict[str, Any]) -> dict[str, Any]:
    sanitized: dict[str, Any] = {}
    for key, value in mapping.items():
        lowered = key.lower()
        if any(marker in lowered for marker in _SENSITIVE_KEYS):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = _redact(value)
        else:
            sanitized[key] = value
    return sanitized


@dataclass(frozen=True)
class DeploymentEvent:
    event: DeploymentEventKind
    environment: str
    version: str
    git_sha: str
    actor: str = "github-actions"
    workflow_url: str = ""
    summary: str = ""
    details: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass(frozen=True)
class NotificationResult:
    delivered: bool
    status: Literal["delivered", "skipped", "failed"]
    status_code: int | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "delivered": self.delivered,
            "status": self.status,
            "status_code": self.status_code,
            "error": self.error,
        }


def format_webhook_payload(event: DeploymentEvent) -> dict[str, Any]:
    """Build a Slack/Discord/generic-webhook compatible JSON payload with secret redaction."""

    short_sha = event.git_sha[:12] if event.git_sha else "unknown"
    headline = f"[Radio Atlas | {event.environment}] {event.event}: {event.version} ({short_sha})"
    if event.summary:
        headline = f"{headline} — {event.summary}"
    if event.workflow_url:
        headline = f"{headline} ({event.workflow_url})"

    return {
        "text": headline,
        "content": headline,
        "radio_atlas": {
            "event": event.event,
            "environment": event.environment,
            "version": event.version,
            "git_sha": event.git_sha,
            "actor": event.actor,
            "workflow_url": event.workflow_url,
            "summary": event.summary,
            "timestamp": event.timestamp,
            "details": _redact(dict(event.details)),
        },
    }


def send_deployment_notification(
    event: DeploymentEvent,
    *,
    webhook_url: str | None = None,
    timeout_seconds: float = 5.0,
    client: httpx.Client | None = None,
) -> NotificationResult:
    """Deliver a deployment notification if webhook_url is configured; otherwise skip cleanly."""

    if not webhook_url or not webhook_url.strip():
        return NotificationResult(delivered=False, status="skipped")

    payload = format_webhook_payload(event)
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout_seconds)
    try:
        response = http.post(webhook_url.strip(), json=payload)
        if 200 <= response.status_code < 300:
            return NotificationResult(
                delivered=True,
                status="delivered",
                status_code=response.status_code,
            )
        return NotificationResult(
            delivered=False,
            status="failed",
            status_code=response.status_code,
            error=f"webhook returned HTTP {response.status_code}",
        )
    except httpx.HTTPError as exc:
        return NotificationResult(
            delivered=False,
            status="failed",
            error=str(exc),
        )
    finally:
        if owns_client:
            http.close()
