"""Automated rollback trigger evaluation and Render rollback execution (Story 3.4, #205)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.deployment.notifications import (
    DeploymentEvent,
    NotificationResult,
    send_deployment_notification,
)
from app.deployment.smoke import SmokeSuiteReport, run_post_deploy_smoke

RENDER_API_BASE_URL = "https://api.render.com/v1"


@dataclass(frozen=True)
class RollbackDecision:
    should_rollback: bool
    reason: str
    failed_paths: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "should_rollback": self.should_rollback,
            "reason": self.reason,
            "failed_paths": list(self.failed_paths),
        }


@dataclass(frozen=True)
class RollbackExecutionResult:
    environment: str
    service_id: str
    target_deploy_id: str
    dry_run: bool
    triggered: bool
    verified: bool
    status_code: int | None
    error: str | None = None
    smoke_report: SmokeSuiteReport | None = None
    notification: NotificationResult | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "environment": self.environment,
            "service_id": self.service_id,
            "target_deploy_id": self.target_deploy_id,
            "dry_run": self.dry_run,
            "triggered": self.triggered,
            "verified": self.verified,
            "status_code": self.status_code,
            "error": self.error,
            "smoke_report": self.smoke_report.as_dict() if self.smoke_report else None,
            "notification": self.notification.as_dict() if self.notification else None,
        }


def should_trigger_rollback(smoke_report: SmokeSuiteReport) -> RollbackDecision:
    """Evaluate a post-deploy smoke test report to decide whether to roll back automatically."""

    if smoke_report.passed:
        return RollbackDecision(
            should_rollback=False,
            reason="all post-deploy smoke checks passed",
            failed_paths=(),
        )

    failed = tuple(check.path for check in smoke_report.checks if not check.passed)
    details = "; ".join(
        f"{check.path}: {check.error or check.status_code}"
        for check in smoke_report.checks
        if not check.passed
    )
    return RollbackDecision(
        should_rollback=True,
        reason=f"post-deploy smoke failure ({details})",
        failed_paths=failed,
    )


def execute_render_rollback(
    *,
    environment: str,
    service_id: str,
    target_deploy_id: str,
    api_key: str | None,
    reason: str,
    version: str = "rollback",
    expected_previous_sha: str | None = None,
    verify_base_url: str | None = None,
    metrics_token: str | None = None,
    webhook_url: str | None = None,
    workflow_url: str = "",
    dry_run: bool = False,
    timeout_seconds: float = 15.0,
    max_verify_attempts: int = 3,
    retry_delay_seconds: float = 2.0,
    client: httpx.Client | None = None,
) -> RollbackExecutionResult:
    """Trigger a Render rollback to a known-good deploy ID, verify health, and notify."""

    send_deployment_notification(
        DeploymentEvent(
            event="rollback_triggered",
            environment=environment,
            version=version,
            git_sha=expected_previous_sha or target_deploy_id,
            workflow_url=workflow_url,
            summary=reason,
            details={"service_id": service_id, "target_deploy_id": target_deploy_id},
        ),
        webhook_url=webhook_url,
        client=client,
    )

    if dry_run:
        notif = send_deployment_notification(
            DeploymentEvent(
                event="rollback_succeeded",
                environment=environment,
                version=version,
                git_sha=expected_previous_sha or target_deploy_id,
                workflow_url=workflow_url,
                summary=f"Dry-run rollback validated ({reason})",
            ),
            webhook_url=webhook_url,
            client=client,
        )
        return RollbackExecutionResult(
            environment=environment,
            service_id=service_id,
            target_deploy_id=target_deploy_id,
            dry_run=True,
            triggered=True,
            verified=True,
            status_code=200,
            notification=notif,
        )

    if not api_key or not service_id or not target_deploy_id:
        err = "RENDER_API_KEY, service_id, and target_deploy_id are required for live rollback"
        notif = send_deployment_notification(
            DeploymentEvent(
                event="rollback_failed",
                environment=environment,
                version=version,
                git_sha=expected_previous_sha or target_deploy_id,
                workflow_url=workflow_url,
                summary=err,
            ),
            webhook_url=webhook_url,
            client=client,
        )
        return RollbackExecutionResult(
            environment=environment,
            service_id=service_id,
            target_deploy_id=target_deploy_id,
            dry_run=False,
            triggered=False,
            verified=False,
            status_code=None,
            error=err,
            notification=notif,
        )

    owns_client = client is None
    http = client or httpx.Client(timeout=timeout_seconds)
    status_code: int | None = None
    try:
        endpoint = (
            f"{RENDER_API_BASE_URL}/services/{service_id}/deploys/{target_deploy_id}/rollback"
        )
        response = http.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
        )
        status_code = response.status_code
        if not (200 <= response.status_code < 300):
            err = f"Render rollback API returned HTTP {response.status_code}"
            notif = send_deployment_notification(
                DeploymentEvent(
                    event="rollback_failed",
                    environment=environment,
                    version=version,
                    git_sha=expected_previous_sha or target_deploy_id,
                    workflow_url=workflow_url,
                    summary=err,
                ),
                webhook_url=webhook_url,
                client=http,
            )
            return RollbackExecutionResult(
                environment=environment,
                service_id=service_id,
                target_deploy_id=target_deploy_id,
                dry_run=False,
                triggered=False,
                verified=False,
                status_code=status_code,
                error=err,
                notification=notif,
            )

        smoke_report: SmokeSuiteReport | None = None
        verified = True
        if verify_base_url:
            smoke_report = run_post_deploy_smoke(
                verify_base_url,
                expected_sha=expected_previous_sha,
                metrics_token=metrics_token,
                max_attempts=max_verify_attempts,
                retry_delay_seconds=retry_delay_seconds,
                client=http,
            )
            verified = smoke_report.passed

        notif = send_deployment_notification(
            DeploymentEvent(
                event="rollback_succeeded" if verified else "rollback_failed",
                environment=environment,
                version=version,
                git_sha=expected_previous_sha or target_deploy_id,
                workflow_url=workflow_url,
                summary=(
                    f"Rollback to {target_deploy_id} verified"
                    if verified
                    else f"Rollback to {target_deploy_id} triggered but post-rollback smoke failed"
                ),
            ),
            webhook_url=webhook_url,
            client=http,
        )
        return RollbackExecutionResult(
            environment=environment,
            service_id=service_id,
            target_deploy_id=target_deploy_id,
            dry_run=False,
            triggered=True,
            verified=verified,
            status_code=status_code,
            error=None if verified else "post-rollback smoke verification failed",
            smoke_report=smoke_report,
            notification=notif,
        )
    except httpx.HTTPError as exc:
        err = f"Render rollback request failed: {exc}"
        notif = send_deployment_notification(
            DeploymentEvent(
                event="rollback_failed",
                environment=environment,
                version=version,
                git_sha=expected_previous_sha or target_deploy_id,
                workflow_url=workflow_url,
                summary=err,
            ),
            webhook_url=webhook_url,
            client=http,
        )
        return RollbackExecutionResult(
            environment=environment,
            service_id=service_id,
            target_deploy_id=target_deploy_id,
            dry_run=False,
            triggered=False,
            verified=False,
            status_code=status_code,
            error=err,
            notification=notif,
        )
    finally:
        if owns_client:
            http.close()
