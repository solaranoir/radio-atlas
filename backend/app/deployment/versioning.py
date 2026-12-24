"""Deterministic build artifact versioning and runtime build metadata (Story 3.2, #203)."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.config import Settings

BASE_APP_VERSION = "0.1.0"
_SAFE_META_RE = re.compile(r"[^0-9A-Za-z-]+")


def _sanitize_meta(value: str) -> str:
    cleaned = _SAFE_META_RE.sub("-", value.strip()).strip("-")
    return cleaned or "unknown"


def format_artifact_version(
    base_version: str = BASE_APP_VERSION,
    *,
    git_sha: str | None = None,
    build_number: int | str | None = None,
) -> str:
    """Format a SemVer 2.0 build artifact version such as ``0.1.0+42.a1b2c3d``."""

    version = base_version.strip().lstrip("v") or BASE_APP_VERSION
    parts: list[str] = []
    if build_number is not None and str(build_number).strip():
        parts.append(_sanitize_meta(str(build_number)))
    if git_sha and git_sha.strip():
        parts.append(_sanitize_meta(git_sha.strip()[:12]))
    if not parts:
        return version
    return f"{version}+{'.'.join(parts)}"


@dataclass(frozen=True)
class BuildInfo:
    app_version: str
    artifact_version: str
    git_sha: str
    short_sha: str
    build_time: str
    environment: str
    service: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "app_version": self.app_version,
            "artifact_version": self.artifact_version,
            "git_sha": self.git_sha,
            "short_sha": self.short_sha,
            "build_time": self.build_time,
            "environment": self.environment,
            "service": self.service,
        }


def resolve_build_info(
    settings: Settings,
    *,
    environ: Mapping[str, str] | None = None,
) -> BuildInfo:
    """Resolve immutable build metadata from app settings and Render/GitHub env vars."""

    env = os.environ if environ is None else environ
    raw_sha = (
        settings.radio_atlas_git_sha
        or env.get("RENDER_GIT_COMMIT", "")
        or env.get("GITHUB_SHA", "")
        or "dev"
    ).strip()
    short_sha = raw_sha[:12] if raw_sha else "dev"
    artifact_version = settings.radio_atlas_build_version.strip() or format_artifact_version(
        BASE_APP_VERSION, git_sha=short_sha
    )
    build_time = settings.radio_atlas_build_time.strip() or "unknown"
    service = settings.radio_atlas_service_name.strip() or "radio-atlas-api"
    return BuildInfo(
        app_version=BASE_APP_VERSION,
        artifact_version=artifact_version,
        git_sha=raw_sha,
        short_sha=short_sha,
        build_time=build_time,
        environment=settings.radio_atlas_env,
        service=service,
    )
