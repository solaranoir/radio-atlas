"""Unit tests for Phase 5 Story 3.4 migration rollback safety and automated rollback (#205)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from app.deployment.migrations_safety import audit_migrations_directory
from app.deployment.rollback import execute_render_rollback, should_trigger_rollback
from app.deployment.smoke import run_post_deploy_smoke

REPO_ROOT = Path(__file__).resolve().parents[4]
REAL_MIGRATIONS_DIR = REPO_ROOT / "backend" / "migrations" / "versions"


def test_real_alembic_migrations_pass_rollback_safety_audit() -> None:
    report = audit_migrations_directory(REAL_MIGRATIONS_DIR)

    assert report.passed is True, report.as_dict()
    assert report.migration_count >= 16
    assert len(report.heads) == 1


def test_migration_safety_flags_empty_downgrade_destructive_upgrade_and_forked_heads(
    tmp_path: Path,
) -> None:
    (tmp_path / "0001_base.py").write_text(
        'revision = "0001"\ndown_revision = None\n'
        "def upgrade():\n    op.create_table('t')\n"
        "def downgrade():\n    op.drop_table('t')\n",
        encoding="utf-8",
    )
    (tmp_path / "0002_bad.py").write_text(
        'revision = "0002"\ndown_revision = "0001"\n'
        "def upgrade():\n    op.drop_column('t', 'old')\n"
        "def downgrade():\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "0003_fork.py").write_text(
        'revision = "0003"\ndown_revision = "0001"\n'
        "def upgrade():\n    op.create_index('ix', 't', ['id'])\n"
        "def downgrade():\n    op.drop_index('ix')\n",
        encoding="utf-8",
    )

    report = audit_migrations_directory(tmp_path)
    assert report.passed is False
    codes = {issue.code for issue in report.issues}
    assert {"destructive_upgrade_op", "empty_downgrade", "non_linear_heads"} <= codes


def test_migration_safety_allows_annotated_rollback_safe_drop(tmp_path: Path) -> None:
    (tmp_path / "0001_clean.py").write_text(
        'revision = "0001"\ndown_revision = None\n'
        "def upgrade():\n"
        "    # rollback-safe: unused column removed two releases after code stop-write\n"
        "    op.drop_column('t', 'legacy')\n"
        "def downgrade():\n"
        "    op.add_column('t', 'legacy')\n",
        encoding="utf-8",
    )

    report = audit_migrations_directory(tmp_path)
    assert report.passed is True


def test_simulated_failed_deploy_triggers_automated_rollback_and_verifies_recovery() -> None:
    """Simulate a broken deploy failing smoke, rolling back via Render API, and recovering."""

    deployed_sha = "badbadbadbad"
    previous_sha = "goodgoodgood"
    state = {"active_sha": deployed_sha, "healthy": False}
    events: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.render.com" and request.url.path.endswith("/rollback"):
            assert request.headers.get("authorization") == "Bearer render-key-123"
            state["active_sha"] = previous_sha
            state["healthy"] = True
            return httpx.Response(201, json={"id": "dep-rollback-1"}, request=request)
        if request.url.host == "hooks.example.test":
            import json

            payload: dict[str, Any] = json.loads(request.content.decode("utf-8"))
            events.append(payload["radio_atlas"]["event"])
            return httpx.Response(200, request=request)
        if request.url.path == "/health":
            if not state["healthy"]:
                return httpx.Response(503, request=request)
            return httpx.Response(200, json={"status": "healthy", "providers": []}, request=request)
        if request.url.path == "/version":
            return httpx.Response(200, json={"git_sha": state["active_sha"]}, request=request)
        return httpx.Response(200, json=[], request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        failed_smoke = run_post_deploy_smoke(
            "https://staging.radio-atlas.example",
            expected_sha=deployed_sha,
            max_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )
        decision = should_trigger_rollback(failed_smoke)
        assert decision.should_rollback is True
        assert "/health" in decision.failed_paths

        rollback_result = execute_render_rollback(
            environment="staging",
            service_id="srv-staging-api",
            target_deploy_id="dep-good-42",
            api_key="render-key-123",
            reason=decision.reason,
            expected_previous_sha=previous_sha,
            verify_base_url="https://staging.radio-atlas.example",
            webhook_url="https://hooks.example.test/notify",
            max_verify_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )

    assert rollback_result.triggered is True
    assert rollback_result.verified is True
    assert rollback_result.smoke_report is not None
    assert rollback_result.smoke_report.observed_sha == previous_sha
    assert events == ["rollback_triggered", "rollback_succeeded"]


def test_rollback_workflow_and_ci_migration_safety_are_wired() -> None:
    rollback_wf = (REPO_ROOT / ".github" / "workflows" / "rollback.yml").read_text(encoding="utf-8")
    assert "scripts.trigger_rollback" in rollback_wf
    assert "environment: ${{ inputs.target_environment }}" in rollback_wf

    ci_wf = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "scripts.check_migration_safety" in ci_wf
