"""Automated post-deploy HTTP smoke test runner (Story 3.2, #203)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Any

import httpx

DEFAULT_SMOKE_ENDPOINTS: tuple[str, ...] = (
    "/health",
    "/version",
    "/metrics",
    "/api/v1/solar-conditions?limit=1",
)


@dataclass(frozen=True)
class SmokeCheckResult:
    path: str
    passed: bool
    status_code: int | None
    duration_ms: float
    attempts: int
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "passed": self.passed,
            "status_code": self.status_code,
            "duration_ms": round(self.duration_ms, 2),
            "attempts": self.attempts,
            "error": self.error,
        }


@dataclass(frozen=True)
class SmokeSuiteReport:
    base_url: str
    passed: bool
    total_duration_ms: float
    expected_sha: str | None
    observed_sha: str | None
    checks: tuple[SmokeCheckResult, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "passed": self.passed,
            "total_duration_ms": round(self.total_duration_ms, 2),
            "expected_sha": self.expected_sha,
            "observed_sha": self.observed_sha,
            "checks": [check.as_dict() for check in self.checks],
        }


def run_post_deploy_smoke(
    base_url: str,
    *,
    endpoints: tuple[str, ...] = DEFAULT_SMOKE_ENDPOINTS,
    expected_sha: str | None = None,
    metrics_token: str | None = None,
    timeout_seconds: float = 10.0,
    max_attempts: int = 3,
    retry_delay_seconds: float = 2.0,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> SmokeSuiteReport:
    """Verify deployed API endpoints are healthy and serving the expected release."""

    normalized_base = base_url.rstrip("/")
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout_seconds)
    suite_started = perf_counter()
    results: list[SmokeCheckResult] = []
    observed_sha: str | None = None

    try:
        for path in endpoints:
            url = f"{normalized_base}{path}"
            headers: dict[str, str] = {}
            if path.startswith("/metrics") and metrics_token:
                headers["Authorization"] = f"Bearer {metrics_token}"

            last_status: int | None = None
            last_error: str | None = None
            passed = False
            check_started = perf_counter()
            attempts_used = 0

            for attempt in range(1, max(1, max_attempts) + 1):
                attempts_used = attempt
                try:
                    response = http.get(url, headers=headers or None)
                    last_status = response.status_code
                    if response.status_code != 200:
                        last_error = f"unexpected HTTP {response.status_code}"
                    elif path == "/version":
                        payload = response.json()
                        observed_sha = str(payload.get("git_sha") or "")
                        if expected_sha and not observed_sha.startswith(expected_sha[:12]):
                            last_error = (
                                f"deployed git_sha {observed_sha!r} does not match "
                                f"expected {expected_sha!r}"
                            )
                        else:
                            passed = True
                            last_error = None
                            break
                    elif path == "/health":
                        payload = response.json()
                        if "status" not in payload or "providers" not in payload:
                            last_error = "health payload missing required fields"
                        else:
                            passed = True
                            last_error = None
                            break
                    else:
                        passed = True
                        last_error = None
                        break
                except (httpx.HTTPError, ValueError) as exc:
                    last_error = str(exc)

                if attempt < max_attempts and retry_delay_seconds > 0:
                    sleep(retry_delay_seconds)

            results.append(
                SmokeCheckResult(
                    path=path,
                    passed=passed,
                    status_code=last_status,
                    duration_ms=(perf_counter() - check_started) * 1000.0,
                    attempts=attempts_used,
                    error=last_error,
                )
            )
    finally:
        if owns_client:
            http.close()

    total_ms = (perf_counter() - suite_started) * 1000.0
    return SmokeSuiteReport(
        base_url=normalized_base,
        passed=all(item.passed for item in results),
        total_duration_ms=total_ms,
        expected_sha=expected_sha,
        observed_sha=observed_sha,
        checks=tuple(results),
    )
