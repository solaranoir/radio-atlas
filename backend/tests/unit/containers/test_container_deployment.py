"""Unit tests for Phase 5 Story 4.5 container build and deployment verification (#212)."""

from __future__ import annotations

from pathlib import Path

import httpx

from app.deployment.container_verify import verify_container_stack

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_verify_container_stack_passes_against_healthy_proxied_stack() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/":
            return httpx.Response(
                200,
                text="<!doctype html><html><body>Radio Atlas</body></html>",
                headers={"X-Content-Type-Options": "nosniff"},
                request=request,
            )
        if path == "/nginx-health":
            return httpx.Response(200, text="ok\n", request=request)
        if path == "/health":
            return httpx.Response(200, json={"status": "healthy", "providers": []}, request=request)
        if path == "/version":
            return httpx.Response(200, json={"git_sha": "abcdef1234567890"}, request=request)
        if path == "/api/v1/solar-conditions":
            return httpx.Response(200, json=[], request=request)
        return httpx.Response(404, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = verify_container_stack(
            "http://127.0.0.1:8080",
            expected_sha="abcdef1234567890",
            max_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )

    assert report.passed is True
    assert len(report.checks) == 5
    assert all(check.passed for check in report.checks)


def test_verify_container_stack_detects_missing_header_sha_mismatch_and_db_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/":
            return httpx.Response(200, text="<html>ok</html>", request=request)
        if path == "/nginx-health":
            return httpx.Response(200, text="ok\n", request=request)
        if path == "/health":
            return httpx.Response(200, json={"status": "healthy", "providers": []}, request=request)
        if path == "/version":
            return httpx.Response(200, json={"git_sha": "000000000000"}, request=request)
        if path == "/api/v1/solar-conditions":
            return httpx.Response(503, json={"error": "db unavailable"}, request=request)
        return httpx.Response(404, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = verify_container_stack(
            "http://127.0.0.1:8080",
            expected_sha="ffffffffffff",
            max_attempts=1,
            retry_delay_seconds=0.0,
            client=client,
        )

    assert report.passed is False
    failed = {check.name for check in report.checks if not check.passed}
    assert failed == {"frontend_spa", "proxied_api_version", "frontend_api_db_connectivity"}


def test_containers_ci_workflow_verifies_builds_startup_connectivity_and_persistence() -> None:
    wf = (REPO_ROOT / ".github" / "workflows" / "containers.yml").read_text(encoding="utf-8")
    assert "docker-compose.prod.yml" in wf
    assert "scripts.verify_container_stack" in wf
    assert "_ci_volume_probe" in wf
    assert "restart db api" in wf
    assert "budget <= 400 MB" in wf
    assert "budget <= 80 MB" in wf
    assert "permissions:" in wf
    assert "timeout-minutes:" in wf
    assert "concurrency:" in wf
