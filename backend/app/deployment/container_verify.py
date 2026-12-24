"""End-to-end HTTP verification for containerized Radio Atlas stack (Story 4.5, #212)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class StackCheckResult:
    name: str
    path: str
    passed: bool
    status_code: int | None
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "passed": self.passed,
            "status_code": self.status_code,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class StackVerificationReport:
    frontend_url: str
    passed: bool
    checks: tuple[StackCheckResult, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "frontend_url": self.frontend_url,
            "passed": self.passed,
            "checks": [c.as_dict() for c in self.checks],
        }


def verify_container_stack(
    frontend_url: str,
    *,
    expected_sha: str | None = None,
    max_attempts: int = 5,
    retry_delay_seconds: float = 2.0,
    timeout_seconds: float = 10.0,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> StackVerificationReport:
    """Verify frontend SPA, Nginx health, API proxy, version metadata, and DB-backed endpoint."""

    base = frontend_url.rstrip("/")
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout_seconds)

    def _get(path: str) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(1, max(1, max_attempts) + 1):
            try:
                resp = http.get(f"{base}{path}")
                if resp.status_code == 200 or attempt == max_attempts:
                    return resp
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt == max_attempts:
                    raise
            if retry_delay_seconds > 0:
                sleep(retry_delay_seconds)
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"failed to GET {path}")

    checks: list[StackCheckResult] = []
    try:
        # 1. Frontend SPA root + security headers
        try:
            r_spa = _get("/")
            has_html = "<html" in r_spa.text.lower() or "<!doctype html" in r_spa.text.lower()
            has_nosniff = r_spa.headers.get("x-content-type-options", "").lower() == "nosniff"
            ok = r_spa.status_code == 200 and has_html and has_nosniff
            checks.append(
                StackCheckResult(
                    name="frontend_spa",
                    path="/",
                    passed=ok,
                    status_code=r_spa.status_code,
                    detail="SPA HTML + security headers ok" if ok else "missing HTML or nosniff",
                )
            )
        except httpx.HTTPError as exc:
            checks.append(StackCheckResult("frontend_spa", "/", False, None, str(exc)))

        # 2. Nginx health endpoint
        try:
            r_nginx = _get("/nginx-health")
            ok = r_nginx.status_code == 200 and "ok" in r_nginx.text.lower()
            checks.append(
                StackCheckResult(
                    name="nginx_health",
                    path="/nginx-health",
                    passed=ok,
                    status_code=r_nginx.status_code,
                    detail="nginx healthy" if ok else r_nginx.text.strip(),
                )
            )
        except httpx.HTTPError as exc:
            checks.append(StackCheckResult("nginx_health", "/nginx-health", False, None, str(exc)))

        # 3. Proxied API /health (frontend -> api)
        try:
            r_health = _get("/health")
            body = r_health.json() if r_health.status_code == 200 else {}
            ok = r_health.status_code == 200 and "status" in body and "providers" in body
            checks.append(
                StackCheckResult(
                    name="proxied_api_health",
                    path="/health",
                    passed=ok,
                    status_code=r_health.status_code,
                    detail="frontend -> api /health ok" if ok else "invalid /health payload",
                )
            )
        except (httpx.HTTPError, ValueError) as exc:
            checks.append(StackCheckResult("proxied_api_health", "/health", False, None, str(exc)))

        # 4. Proxied API /version + expected SHA
        try:
            r_ver = _get("/version")
            body = r_ver.json() if r_ver.status_code == 200 else {}
            observed = str(body.get("git_sha") or "")
            sha_ok = not expected_sha or observed.startswith(expected_sha[:12])
            ok = r_ver.status_code == 200 and bool(observed) and sha_ok
            checks.append(
                StackCheckResult(
                    name="proxied_api_version",
                    path="/version",
                    passed=ok,
                    status_code=r_ver.status_code,
                    detail=(
                        f"git_sha={observed[:12]}"
                        if ok
                        else f"observed={observed!r}, expected={expected_sha!r}"
                    ),
                )
            )
        except (httpx.HTTPError, ValueError) as exc:
            checks.append(
                StackCheckResult("proxied_api_version", "/version", False, None, str(exc))
            )

        # 5. Proxied DB-backed API endpoint (frontend -> api -> postgres)
        try:
            r_db = _get("/api/v1/solar-conditions?limit=1")
            payload = r_db.json() if r_db.status_code == 200 else None
            ok = r_db.status_code == 200 and isinstance(payload, list)
            checks.append(
                StackCheckResult(
                    name="frontend_api_db_connectivity",
                    path="/api/v1/solar-conditions?limit=1",
                    passed=ok,
                    status_code=r_db.status_code,
                    detail="frontend -> api -> db query ok" if ok else "unexpected DB API response",
                )
            )
        except (httpx.HTTPError, ValueError) as exc:
            checks.append(
                StackCheckResult(
                    "frontend_api_db_connectivity",
                    "/api/v1/solar-conditions?limit=1",
                    False,
                    None,
                    str(exc),
                )
            )
    finally:
        if owns_client:
            http.close()

    return StackVerificationReport(
        frontend_url=base,
        passed=all(c.passed for c in checks),
        checks=tuple(checks),
    )
