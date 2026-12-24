"""Unit tests for Phase 5 Story 3.3 environment promotion gates and configs (#204)."""

from __future__ import annotations

from pathlib import Path

from app.deployment.promotion import (
    evaluate_promotion_gate,
    validate_environment_config,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


def _load_env_template(name: str) -> dict[str, str]:
    path = REPO_ROOT / "infra" / "environments" / name
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        values[k.strip()] = v.strip()
    return values


def test_staging_and_production_env_templates_pass_validation() -> None:
    staging_report = validate_environment_config(
        "staging", _load_env_template("staging.env.example")
    )
    prod_report = validate_environment_config(
        "production", _load_env_template("production.env.example")
    )

    assert staging_report.passed is True
    assert prod_report.passed is True


def test_production_config_rejects_localhost_cors_and_default_tokens() -> None:
    bad_prod = {
        "RADIO_ATLAS_ENV": "production",
        "RUN_MIGRATIONS_ON_START": "true",
        "RADIO_ATLAS_DATABASE_URL": "postgresql+psycopg://radio_atlas:radio_atlas_dev@localhost:5432/db",
        "RADIO_ATLAS_DB_POOL_SIZE": "10",
        "RADIO_ATLAS_DB_MAX_OVERFLOW": "5",
        "RADIO_ATLAS_CORS_ORIGINS": '["http://localhost:5173"]',
        "RADIO_ATLAS_METRICS_TOKEN": "radio-atlas-dev",
    }
    report = validate_environment_config("production", bad_prod)
    assert report.passed is False
    failed = {check.name for check in report.checks if not check.passed}
    assert {
        "migrations_run_in_predeploy",
        "database_url_non_local",
        "db_pool_within_budget",
        "production_cors_non_local",
        "production_no_default_tokens",
    } <= failed


def test_promotion_gate_blocks_production_without_matching_staging_smoke() -> None:
    missing_smoke = evaluate_promotion_gate(
        target_environment="production",
        git_sha="abcdef1234567890",
        ci_passed=True,
        staging_smoke_report=None,
    )
    assert missing_smoke.passed is False

    mismatched_sha = evaluate_promotion_gate(
        target_environment="production",
        git_sha="abcdef1234567890",
        ci_passed=True,
        staging_smoke_report={"passed": True, "observed_sha": "111111111111"},
    )
    assert mismatched_sha.passed is False

    verified = evaluate_promotion_gate(
        target_environment="production",
        git_sha="abcdef1234567890",
        ci_passed=True,
        staging_smoke_report={"passed": True, "observed_sha": "abcdef1234567890"},
        env_vars=_load_env_template("production.env.example"),
    )
    assert verified.passed is True


def test_promote_workflow_and_staging_blueprint_define_environments() -> None:
    promote = (REPO_ROOT / ".github" / "workflows" / "promote.yml").read_text(encoding="utf-8")
    assert "environment: ${{ inputs.target_environment }}" in promote
    assert "scripts.check_promotion_gate" in promote
    assert "scripts.post_deploy_smoke" in promote

    staging_blueprint = (REPO_ROOT / "render.staging.yaml").read_text(encoding="utf-8")
    assert "radio-atlas-staging-api" in staging_blueprint
    assert "RADIO_ATLAS_ENV" in staging_blueprint
    assert "value: staging" in staging_blueprint
