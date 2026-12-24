"""Unit tests verifying Phase 5 Story 3.1 CI hardening invariants (#202)."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"


def _read_workflow(name: str) -> str:
    return (WORKFLOWS_DIR / name).read_text(encoding="utf-8")


def test_ci_workflows_declare_least_privilege_permissions_and_concurrency() -> None:
    for filename in ("ci.yml", "frontend.yml", "live-tests.yml", "security.yml"):
        content = _read_workflow(filename)
        assert "permissions:" in content, f"{filename} missing permissions block"
        assert "contents: read" in content, f"{filename} missing contents: read"
        assert "concurrency:" in content, f"{filename} missing concurrency block"
        assert "cancel-in-progress: true" in content, f"{filename} missing cancel-in-progress"
        assert "timeout-minutes:" in content, f"{filename} missing job timeout-minutes"


def test_backend_ci_runs_parallel_static_security_and_coverage_gate() -> None:
    content = _read_workflow("ci.yml")
    assert "lint-typecheck-security:" in content
    assert "ruff check app --select S" in content
    assert "cache: pip" in content
    assert "--cov=app" in content
    match = re.search(r"--cov-fail-under=(\d+)", content)
    assert match is not None
    assert int(match.group(1)) >= 85


def test_security_workflow_covers_dependency_review_pip_audit_and_npm_audit() -> None:
    content = _read_workflow("security.yml")
    assert "actions/dependency-review-action@v4" in content
    assert "pip-audit" in content
    assert "npm audit --omit=dev --audit-level=high" in content
    assert "schedule:" in content


def test_frontend_ci_caches_dependencies_in_both_jobs_and_audits_prod_deps() -> None:
    content = _read_workflow("frontend.yml")
    assert "cache: npm" in content
    assert "actions/cache@v4" in content
    assert "npm audit --omit=dev --audit-level=high" in content
    assert "npm run test:ci" in content
