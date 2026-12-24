"""End-to-end CI/CD pipeline verification tests (Phase 5 Story 3.5, #206)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

from app.deployment.migrations_safety import audit_migrations_directory
from app.deployment.notifications import (
    DeploymentEvent,
    DeploymentEventKind,
    format_webhook_payload,
    send_deployment_notification,
)
from app.deployment.promotion import evaluate_promotion_gate
from app.deployment.rollback import execute_render_rollback, should_trigger_rollback
from app.deployment.smoke import run_post_deploy_smoke
from app.deployment.versioning import format_artifact_version

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DIR = REPO_ROOT / "backend"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"


def _run_cli(module: str, args: list[str]) -> int:
    proc = subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode


def test_all_github_workflows_parse_and_enforce_hardening_policies() -> None:
    workflows = sorted(WORKFLOWS_DIR.glob("*.yml"))
    names = {wf.name for wf in workflows}
    assert {
        "ci.yml",
        "frontend.yml",
        "live-tests.yml",
        "security.yml",
        "deploy.yml",
        "promote.yml",
        "rollback.yml",
    } <= names

    for wf in workflows:
        text = wf.read_text(encoding="utf-8")
        assert "permissions:" in text, f"{wf.name} missing permissions"
        assert "timeout-minutes:" in text, f"{wf.name} missing timeout-minutes"
        assert "concurrency:" in text, f"{wf.name} missing concurrency"
        assert not re.search(r"(?m)^\s*permissions:\s*write-all\b", text), (
            f"{wf.name} must never use write-all permissions"
        )


def test_failing_builds_block_ci_and_prevent_deployment(tmp_path: Path) -> None:
    # 1. Unsafe migration returns non-zero CLI exit code.
    bad_dir = tmp_path / "migrations"
    bad_dir.mkdir()
    (bad_dir / "0001_unsafe.py").write_text(
        'revision = "0001"\ndown_revision = None\n'
        "def upgrade():\n    op.drop_table('spots')\n"
        "def downgrade():\n    pass\n",
        encoding="utf-8",
    )
    assert _run_cli("scripts.check_migration_safety", ["--versions-dir", str(bad_dir)]) == 1

    # 2. Failed CI blocks promotion gate CLI (omitting --ci-passed).
    assert (
        _run_cli(
            "scripts.check_promotion_gate",
            [
                "--target-environment",
                "staging",
                "--git-sha",
                "abcdef123456",
            ],
        )
        == 1
    )

    # 3. deploy.yml requires Backend CI workflow_run.conclusion == 'success'.
    deploy_wf = (WORKFLOWS_DIR / "deploy.yml").read_text(encoding="utf-8")
    assert "github.event.workflow_run.conclusion == 'success'" in deploy_wf


def test_deployment_gating_logic_from_staging_to_production(tmp_path: Path) -> None:
    target_sha = "7777777888889999"
    smoke_file = tmp_path / "staging-smoke.json"
    smoke_file.write_text(
        json.dumps({"passed": True, "observed_sha": target_sha}),
        encoding="utf-8",
    )
    prod_env = REPO_ROOT / "infra" / "environments" / "production.env.example"

    # Passing CI + matching staging smoke + compliant prod config => exit 0.
    assert (
        _run_cli(
            "scripts.check_promotion_gate",
            [
                "--target-environment",
                "production",
                "--git-sha",
                target_sha,
                "--ci-passed",
                "--staging-smoke-report",
                str(smoke_file),
                "--env-file",
                str(prod_env),
            ],
        )
        == 0
    )

    # Stale staging smoke report on older commit => exit 1.
    smoke_file.write_text(
        json.dumps({"passed": True, "observed_sha": "111111122222"}),
        encoding="utf-8",
    )
    assert (
        _run_cli(
            "scripts.check_promotion_gate",
            [
                "--target-environment",
                "production",
                "--git-sha",
                target_sha,
                "--ci-passed",
                "--staging-smoke-report",
                str(smoke_file),
                "--env-file",
                str(prod_env),
            ],
        )
        == 1
    )


def test_rollback_execution_handles_success_failure_and_dry_run() -> None:
    # 1. CLI dry-run exits 0 cleanly without external network calls.
    assert (
        _run_cli(
            "scripts.trigger_rollback",
            [
                "--environment",
                "staging",
                "--service-id",
                "srv-staging",
                "--target-deploy-id",
                "dep-prev-ok",
                "--reason",
                "Pipeline dry-run test",
                "--dry-run",
            ],
        )
        == 0
    )

    # 2. Failed Render API call (HTTP 500) reports failure and notifies rollback_failed.
    seen_events: list[str] = []

    def failing_render_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.render.com":
            return httpx.Response(500, json={"message": "render outage"}, request=request)
        if request.url.host == "hooks.example.test":
            payload: dict[str, Any] = json.loads(request.content.decode("utf-8"))
            seen_events.append(payload["radio_atlas"]["event"])
            return httpx.Response(200, request=request)
        return httpx.Response(500, request=request)

    with httpx.Client(transport=httpx.MockTransport(failing_render_handler)) as client:
        failed = execute_render_rollback(
            environment="production",
            service_id="srv-prod-api",
            target_deploy_id="dep-last-good",
            api_key="render-key",
            reason="Simulated rollback API error",
            webhook_url="https://hooks.example.test/alerts",
            client=client,
        )

    assert failed.triggered is False
    assert failed.verified is False
    assert failed.status_code == 500
    assert seen_events == ["rollback_triggered", "rollback_failed"]


def test_notification_delivery_across_all_lifecycle_events_and_error_paths() -> None:
    delivered_events: list[dict[str, Any]] = []
    all_kinds: tuple[DeploymentEventKind, ...] = (
        "deploy_started",
        "deploy_succeeded",
        "deploy_failed",
        "rollback_triggered",
        "rollback_succeeded",
        "rollback_failed",
    )

    def ok_handler(request: httpx.Request) -> httpx.Response:
        delivered_events.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, request=request)

    with httpx.Client(transport=httpx.MockTransport(ok_handler)) as client:
        for kind in all_kinds:
            event = DeploymentEvent(
                event=kind,
                environment="staging",
                version=format_artifact_version("0.1.0", git_sha="abcdef123456", build_number=5),
                git_sha="abcdef1234567890",
                details={
                    "nested": {"render_api_key": "super-secret", "webhook_hook": "https://x"},
                    "ok_count": 4,
                },
            )
            payload = format_webhook_payload(event)
            assert payload["radio_atlas"]["details"]["nested"]["render_api_key"] == "[REDACTED]"
            assert payload["radio_atlas"]["details"]["nested"]["webhook_hook"] == "[REDACTED]"
            result = send_deployment_notification(
                event,
                webhook_url="https://hooks.example.test/deploy",
                client=client,
            )
            assert result.delivered is True

    assert [item["radio_atlas"]["event"] for item in delivered_events] == list(all_kinds)

    # Non-2xx webhook failure returns failed status cleanly.
    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, request=request)

    with httpx.Client(transport=httpx.MockTransport(fail_handler)) as client:
        failed_result = send_deployment_notification(
            DeploymentEvent(
                event="deploy_failed",
                environment="production",
                version="0.1.0+5.abcdef123456",
                git_sha="abcdef123456",
            ),
            webhook_url="https://hooks.example.test/deploy",
            client=client,
        )
    assert failed_result.delivered is False
    assert failed_result.status == "failed"
    assert failed_result.status_code == 502

    # CLI with no webhook URL skips cleanly and returns 0.
    assert (
        _run_cli(
            "scripts.notify_deploy",
            [
                "--event",
                "deploy_succeeded",
                "--environment",
                "staging",
                "--version",
                "0.1.0+1.abcdef123456",
                "--git-sha",
                "abcdef123456",
                "--webhook-url",
                "",
            ],
        )
        == 0
    )


def test_full_release_pipeline_simulation_end_to_end() -> None:
    """Walk a release through migration check -> deploy -> smoke fail -> rollback -> recover."""

    migrations_report = audit_migrations_directory(
        REPO_ROOT / "backend" / "migrations" / "versions"
    )
    assert migrations_report.passed is True

    # Healthy staging promotion gate passes.
    gate = evaluate_promotion_gate(
        target_environment="staging",
        git_sha="a1b2c3d4e5f6",
        ci_passed=True,
    )
    assert gate.passed is True

    # Simulate broken release failing /health, triggering automatic rollback and recovery.
    live_state = {"sha": "a1b2c3d4e5f6", "healthy": False}

    def sim_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.render.com":
            live_state["sha"] = "000011112222"
            live_state["healthy"] = True
            return httpx.Response(201, json={"id": "dep-rb"}, request=request)
        if request.url.path == "/health":
            return httpx.Response(
                200 if live_state["healthy"] else 503,
                json={"status": "healthy", "providers": []} if live_state["healthy"] else None,
                request=request,
            )
        if request.url.path == "/version":
            return httpx.Response(200, json={"git_sha": live_state["sha"]}, request=request)
        return httpx.Response(200, json=[], request=request)

    with httpx.Client(transport=httpx.MockTransport(sim_handler)) as client:
        smoke = run_post_deploy_smoke(
            "https://staging.radio-atlas.example",
            expected_sha="a1b2c3d4e5f6",
            max_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )
        decision = should_trigger_rollback(smoke)
        assert decision.should_rollback is True

        rb = execute_render_rollback(
            environment="staging",
            service_id="srv-staging",
            target_deploy_id="dep-good",
            api_key="render-key",
            reason=decision.reason,
            expected_previous_sha="000011112222",
            verify_base_url="https://staging.radio-atlas.example",
            max_verify_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )
        assert rb.triggered and rb.verified
