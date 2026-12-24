"""Runnable end-to-end CI/CD pipeline verification drill (Phase 5 Story 3.5, #206).

Usage:
    cd backend
    python -m scripts.verify_cicd_pipeline
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx

from app.deployment.migrations_safety import audit_migrations_directory
from app.deployment.notifications import DeploymentEvent, send_deployment_notification
from app.deployment.promotion import evaluate_promotion_gate, validate_environment_config
from app.deployment.rollback import execute_render_rollback, should_trigger_rollback
from app.deployment.smoke import run_post_deploy_smoke
from app.deployment.versioning import format_artifact_version

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip()
    return values


def run_verification_drill() -> dict[str, Any]:
    migrations = audit_migrations_directory(REPO_ROOT / "backend" / "migrations" / "versions")
    prod_env = _load_env(REPO_ROOT / "infra" / "environments" / "production.env.example")
    prod_config = validate_environment_config("production", prod_env)

    blocked_gate = evaluate_promotion_gate(
        target_environment="production",
        git_sha="abcdef123456",
        ci_passed=False,
    )
    allowed_gate = evaluate_promotion_gate(
        target_environment="production",
        git_sha="abcdef123456",
        ci_passed=True,
        staging_smoke_report={"passed": True, "observed_sha": "abcdef123456"},
        env_vars=prod_env,
    )

    state = {"sha": "badbadbadbad", "healthy": False}
    notified: list[str] = []

    def sim_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.render.com":
            state["sha"] = "goodgoodgood"
            state["healthy"] = True
            return httpx.Response(201, json={"id": "dep-rollback"}, request=request)
        if request.url.host == "hooks.example.test":
            payload: dict[str, Any] = json.loads(request.content.decode("utf-8"))
            notified.append(payload["radio_atlas"]["event"])
            return httpx.Response(200, request=request)
        if request.url.path == "/health":
            return httpx.Response(
                200 if state["healthy"] else 503,
                json={"status": "healthy", "providers": []} if state["healthy"] else None,
                request=request,
            )
        if request.url.path == "/version":
            return httpx.Response(200, json={"git_sha": state["sha"]}, request=request)
        return httpx.Response(200, json=[], request=request)

    with httpx.Client(transport=httpx.MockTransport(sim_handler)) as client:
        failed_smoke = run_post_deploy_smoke(
            "https://staging.radio-atlas.example",
            expected_sha="badbadbadbad",
            max_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )
        rollback_decision = should_trigger_rollback(failed_smoke)
        rollback_result = execute_render_rollback(
            environment="staging",
            service_id="srv-staging-api",
            target_deploy_id="dep-prev-good",
            api_key="simulated-render-key",
            reason=rollback_decision.reason,
            expected_previous_sha="goodgoodgood",
            verify_base_url="https://staging.radio-atlas.example",
            webhook_url="https://hooks.example.test/deploy",
            max_verify_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )
        deploy_notif = send_deployment_notification(
            DeploymentEvent(
                event="deploy_succeeded",
                environment="production",
                version=format_artifact_version("0.1.0", git_sha="abcdef123456", build_number=1),
                git_sha="abcdef123456",
            ),
            webhook_url="https://hooks.example.test/deploy",
            client=client,
        )

    checks = {
        "migrations_rollback_safe": migrations.passed,
        "production_env_template_valid": prod_config.passed,
        "failing_ci_blocked": not blocked_gate.passed,
        "verified_staging_promotion_allowed": allowed_gate.passed,
        "failed_deploy_triggers_rollback": rollback_decision.should_rollback,
        "rollback_executed_and_verified": rollback_result.triggered and rollback_result.verified,
        "notifications_delivered": deploy_notif.delivered
        and notified == ["rollback_triggered", "rollback_succeeded", "deploy_succeeded"],
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "notifications_observed": notified,
    }


def main() -> int:
    report = run_verification_drill()
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
