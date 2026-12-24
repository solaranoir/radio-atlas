"""Unit tests for Story 3.2 continuous deployment, versioning, smoke tests, and notifications."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.deployment.notifications import (
    DeploymentEvent,
    format_webhook_payload,
    send_deployment_notification,
)
from app.deployment.smoke import run_post_deploy_smoke
from app.deployment.versioning import format_artifact_version, resolve_build_info
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_format_artifact_version_produces_semver_build_metadata() -> None:
    assert format_artifact_version("0.1.0", git_sha="abcdef1234567890", build_number=42) == (
        "0.1.0+42.abcdef123456"
    )
    assert format_artifact_version("v0.2.0", git_sha="deadbeef") == "0.2.0+deadbeef"
    assert format_artifact_version("0.1.0") == "0.1.0"


def test_resolve_build_info_falls_back_to_render_git_commit() -> None:
    settings = Settings(
        radio_atlas_database_url="postgresql+psycopg://radio_atlas:test@localhost:5432/test",
        radio_atlas_env="production",
        radio_atlas_service_name="radio-atlas-api",
    )
    info = resolve_build_info(
        settings,
        environ={"RENDER_GIT_COMMIT": "1234567890abcdef1234567890abcdef"},
    )
    assert info.short_sha == "1234567890ab"
    assert info.artifact_version == "0.1.0+1234567890ab"
    assert info.environment == "production"
    assert info.service == "radio-atlas-api"


def test_version_endpoint_returns_build_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RADIO_ATLAS_BUILD_VERSION", "0.1.0+99.cafe12345678")
    monkeypatch.setenv("RADIO_ATLAS_GIT_SHA", "cafe1234567890")
    monkeypatch.setenv("RADIO_ATLAS_BUILD_TIME", "2026-12-24T07:00:00Z")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        response = client.get("/version")
        assert response.status_code == 200
        body = response.json()
        assert body["artifact_version"] == "0.1.0+99.cafe12345678"
        assert body["short_sha"] == "cafe12345678"
        assert body["build_time"] == "2026-12-24T07:00:00Z"
    finally:
        get_settings.cache_clear()


def test_post_deploy_smoke_passes_with_retries_and_sha_verification() -> None:
    attempts_by_path: dict[str, int] = {}
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        attempts_by_path[path] = attempts_by_path.get(path, 0) + 1
        if path == "/health":
            if attempts_by_path[path] == 1:
                return httpx.Response(503, request=request)
            return httpx.Response(
                200,
                json={"status": "healthy", "providers": []},
                request=request,
            )
        if path == "/version":
            return httpx.Response(
                200,
                json={"git_sha": "abcdef1234567890", "artifact_version": "0.1.0+7.abcdef123456"},
                request=request,
            )
        if path == "/metrics":
            seen_auth.append(request.headers.get("authorization"))
            return httpx.Response(200, text="# HELP ok\n", request=request)
        return httpx.Response(200, json=[], request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = run_post_deploy_smoke(
            "https://staging.radio-atlas.example",
            expected_sha="abcdef1234567890",
            metrics_token="secret-token",
            max_attempts=3,
            retry_delay_seconds=0.0,
            client=client,
        )

    assert report.passed is True
    assert report.observed_sha == "abcdef1234567890"
    assert attempts_by_path["/health"] == 2
    assert seen_auth == ["Bearer secret-token"]


def test_post_deploy_smoke_fails_on_sha_mismatch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/version":
            return httpx.Response(200, json={"git_sha": "000000000000"}, request=request)
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "healthy", "providers": []}, request=request)
        return httpx.Response(200, json=[], request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = run_post_deploy_smoke(
            "https://staging.radio-atlas.example",
            expected_sha="ffffffffffff",
            max_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )

    assert report.passed is False
    version_check = next(c for c in report.checks if c.path == "/version")
    assert version_check.passed is False
    assert "does not match" in (version_check.error or "")


def test_deployment_notification_redacts_secrets_and_delivers_webhook() -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(204, request=request)

    event = DeploymentEvent(
        event="deploy_succeeded",
        environment="staging",
        version="0.1.0+12.abcdef123456",
        git_sha="abcdef1234567890",
        summary="Smoke checks passed",
        details={"api_token": "top-secret", "checks_passed": 4},
    )
    payload = format_webhook_payload(event)
    assert payload["radio_atlas"]["details"]["api_token"] == "[REDACTED]"
    assert payload["radio_atlas"]["details"]["checks_passed"] == 4

    # Skips cleanly when webhook URL is unset.
    skipped = send_deployment_notification(event, webhook_url=None)
    assert skipped.status == "skipped" and not skipped.delivered

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        delivered = send_deployment_notification(
            event,
            webhook_url="https://hooks.example.test/deploy",
            client=client,
        )
    assert delivered.delivered is True
    assert delivered.status == "delivered"
    assert len(captured) == 1
    assert "deploy_succeeded" in captured[0]["text"]


def test_deploy_workflow_exists_and_wires_versioning_smoke_and_notifications() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    assert "workflow_run:" in workflow
    assert "Backend CI" in workflow
    assert "scripts.post_deploy_smoke" in workflow
    assert "scripts.notify_deploy" in workflow
    assert "BUILD_VERSION=" in workflow
