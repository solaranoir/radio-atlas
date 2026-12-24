"""Unit tests verifying Phase 5 Story 4.2 Docker image optimization and caching (#209)."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_backend_dockerfile_uses_buildkit_cache_strips_tooling_and_avoids_chown_layer() -> None:
    content = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert content.startswith("# syntax=docker/dockerfile:1.7")
    assert "--mount=type=cache,target=/root/.cache/pip" in content
    assert "AS prod-venv" in content
    assert "pip uninstall -y pip setuptools wheel" in content

    runtime = content.split("AS runtime", 1)[1]
    runtime_instructions = "\n".join(
        line for line in runtime.splitlines() if not line.strip().startswith("#")
    )
    assert "chown -R" not in runtime_instructions
    assert "COPY --from=prod-venv --chown=appuser:appuser" in runtime_instructions
    assert "--chmod=0755 scripts/start-api.sh" in runtime_instructions
    # Keep runtime stage lean: <= 10 layer-creating RUN/COPY instructions.
    layer_ops = [
        line.strip() for line in runtime.splitlines() if line.strip().startswith(("RUN ", "COPY "))
    ]
    assert len(layer_ops) <= 8


def test_frontend_dockerfile_uses_buildkit_npm_cache_and_selective_copy() -> None:
    content = (REPO_ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert content.startswith("# syntax=docker/dockerfile:1.7")
    assert "--mount=type=cache,target=/root/.npm" in content
    assert "npm ci --prefer-offline" in content
    assert "COPY . ." not in content


def test_dockerignore_files_exclude_tests_docs_and_caches() -> None:
    backend_ignore = (REPO_ROOT / "backend" / ".dockerignore").read_text(encoding="utf-8")
    for pattern in ("tests/", "docs/", "benchmarks/", ".pytest_cache/", "coverage.xml"):
        assert pattern in backend_ignore

    frontend_ignore = (REPO_ROOT / "frontend" / ".dockerignore").read_text(encoding="utf-8")
    for pattern in ("node_modules/", "dist/", "tests/", "coverage/", "playwright-report/"):
        assert pattern in frontend_ignore


def test_deploy_workflow_enables_buildx_gha_cache_for_both_images() -> None:
    deploy = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    assert "docker/setup-buildx-action@v3" in deploy
    assert "docker/build-push-action@v6" in deploy
    assert "cache-from: type=gha,scope=backend" in deploy
    assert "cache-from: type=gha,scope=frontend" in deploy
