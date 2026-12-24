"""Unit tests verifying Phase 5 Story 4.1 production Dockerfiles (#208)."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DOCKERFILE = REPO_ROOT / "backend" / "Dockerfile"
FRONTEND_DOCKERFILE = REPO_ROOT / "frontend" / "Dockerfile"
FRONTEND_NGINX_CONF = REPO_ROOT / "frontend" / "nginx.conf"


def _from_lines(content: str) -> list[str]:
    return [line.strip() for line in content.splitlines() if line.strip().startswith("FROM ")]


def test_backend_dockerfile_is_multistage_pinned_non_root_and_production_only() -> None:
    content = BACKEND_DOCKERFILE.read_text(encoding="utf-8")
    from_lines = _from_lines(content)

    assert len(from_lines) >= 3
    assert any("AS builder" in line for line in from_lines)
    assert any("AS runtime" in line for line in from_lines)
    assert from_lines[-1].endswith("AS runtime")

    # External base image must be pinned to an exact version, never :latest.
    assert re.search(r"^FROM python:3\.12\.\d+-slim-bookworm AS base$", content, re.MULTILINE)
    assert ":latest" not in content

    # Runtime stage runs non-root, defines healthcheck, and excludes dev deps/tests.
    runtime_stage = content.split("AS runtime", 1)[1]
    assert "USER appuser" in runtime_stage
    assert "HEALTHCHECK" in runtime_stage
    assert "org.opencontainers.image.revision" in runtime_stage
    assert "COPY tests" not in runtime_stage
    assert ".[dev]" not in runtime_stage


def test_frontend_dockerfile_is_multistage_pinned_and_unprivileged() -> None:
    content = FRONTEND_DOCKERFILE.read_text(encoding="utf-8")
    from_lines = _from_lines(content)

    assert len(from_lines) == 2
    assert re.search(r"^FROM node:24\.\d+\.\d+-alpine3\.\d+ AS builder$", content, re.MULTILINE)
    assert re.search(
        r"^FROM nginxinc/nginx-unprivileged:1\.\d+\.\d+-alpine3\.\d+ AS runtime$",
        content,
        re.MULTILINE,
    )
    assert ":latest" not in content
    assert "USER 101" in content
    assert "EXPOSE 8080" in content
    assert "HEALTHCHECK" in content
    assert "org.opencontainers.image.revision" in content


def test_frontend_nginx_config_supports_spa_health_and_security_headers() -> None:
    nginx = FRONTEND_NGINX_CONF.read_text(encoding="utf-8")
    assert "listen 8080;" in nginx
    assert "server_tokens off;" in nginx
    assert "try_files $uri $uri/ /index.html;" in nginx
    assert "location = /nginx-health" in nginx
    assert "X-Content-Type-Options" in nginx
    assert "X-Frame-Options" in nginx
    assert "Referrer-Policy" in nginx
