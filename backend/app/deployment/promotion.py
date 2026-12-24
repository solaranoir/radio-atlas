"""Environment promotion gate checks and configuration validation (Story 3.3, #204)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

EnvironmentName = Literal["staging", "production"]

_INSECURE_TOKENS = frozenset({"radio-atlas-dev", "dev-token", "changeme", "secret", "password"})


@dataclass(frozen=True)
class GateCheck:
    name: str
    passed: bool
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class PromotionGateReport:
    target_environment: EnvironmentName
    passed: bool
    checks: tuple[GateCheck, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "target_environment": self.target_environment,
            "passed": self.passed,
            "checks": [check.as_dict() for check in self.checks],
        }


def validate_environment_config(
    environment: EnvironmentName,
    env_vars: Mapping[str, str],
) -> PromotionGateReport:
    """Validate environment-specific configuration invariants before deployment/promotion."""

    checks: list[GateCheck] = []

    configured_env = env_vars.get("RADIO_ATLAS_ENV", "").strip()
    checks.append(
        GateCheck(
            name="env_matches_target",
            passed=configured_env == environment,
            detail=(
                f"RADIO_ATLAS_ENV={configured_env!r}"
                if configured_env == environment
                else f"expected RADIO_ATLAS_ENV={environment!r}, got {configured_env!r}"
            ),
        )
    )

    migrations_on_start = env_vars.get("RUN_MIGRATIONS_ON_START", "false").strip().lower()
    checks.append(
        GateCheck(
            name="migrations_run_in_predeploy",
            passed=migrations_on_start == "false",
            detail="RUN_MIGRATIONS_ON_START must be 'false' (use preDeployCommand)",
        )
    )

    db_url = env_vars.get("RADIO_ATLAS_DATABASE_URL", "").strip()
    has_safe_db = bool(db_url) and "localhost" not in db_url and "radio_atlas_dev" not in db_url
    checks.append(
        GateCheck(
            name="database_url_non_local",
            passed=has_safe_db,
            detail=(
                "database URL configured for remote environment"
                if has_safe_db
                else "RADIO_ATLAS_DATABASE_URL missing or points to localhost/dev credentials"
            ),
        )
    )

    try:
        pool_size = int(env_vars.get("RADIO_ATLAS_DB_POOL_SIZE", "4"))
        max_overflow = int(env_vars.get("RADIO_ATLAS_DB_MAX_OVERFLOW", "2"))
        pool_ok = pool_size >= 1 and max_overflow >= 0 and (pool_size + max_overflow) <= 6
        pool_detail = f"pool_size={pool_size}, max_overflow={max_overflow} (max <= 6 per service)"
    except ValueError:
        pool_ok = False
        pool_detail = "RADIO_ATLAS_DB_POOL_SIZE / MAX_OVERFLOW must be valid integers"
    checks.append(GateCheck(name="db_pool_within_budget", passed=pool_ok, detail=pool_detail))

    if environment == "production":
        cors = env_vars.get("RADIO_ATLAS_CORS_ORIGINS", "").strip()
        cors_ok = bool(cors) and "localhost" not in cors and "127.0.0.1" not in cors
        checks.append(
            GateCheck(
                name="production_cors_non_local",
                passed=cors_ok,
                detail=(
                    "production CORS origins set without localhost"
                    if cors_ok
                    else "production RADIO_ATLAS_CORS_ORIGINS missing or includes localhost"
                ),
            )
        )

        metrics_token = env_vars.get("RADIO_ATLAS_METRICS_TOKEN", "").strip().lower()
        token_ok = not metrics_token or metrics_token not in _INSECURE_TOKENS
        checks.append(
            GateCheck(
                name="production_no_default_tokens",
                passed=token_ok,
                detail=(
                    "no default/dev token values detected"
                    if token_ok
                    else "production RADIO_ATLAS_METRICS_TOKEN uses an insecure default value"
                ),
            )
        )

    return PromotionGateReport(
        target_environment=environment,
        passed=all(check.passed for check in checks),
        checks=tuple(checks),
    )


def evaluate_promotion_gate(
    *,
    target_environment: EnvironmentName,
    git_sha: str,
    ci_passed: bool,
    staging_smoke_report: Mapping[str, Any] | None = None,
    env_vars: Mapping[str, str] | None = None,
) -> PromotionGateReport:
    """Evaluate all promotion gates required before deploying a commit to an environment."""

    checks: list[GateCheck] = []
    cleaned_sha = git_sha.strip()

    checks.append(
        GateCheck(
            name="valid_git_sha",
            passed=len(cleaned_sha) >= 7,
            detail=(
                f"promoting commit {cleaned_sha[:12]}"
                if len(cleaned_sha) >= 7
                else "git_sha must be at least 7 characters"
            ),
        )
    )

    checks.append(
        GateCheck(
            name="ci_verified",
            passed=ci_passed,
            detail="CI passed on target commit" if ci_passed else "CI has not passed on commit",
        )
    )

    if target_environment == "production":
        if staging_smoke_report is None:
            checks.append(
                GateCheck(
                    name="staging_smoke_verified",
                    passed=False,
                    detail="staging smoke report is required before promoting to production",
                )
            )
        else:
            smoke_passed = bool(staging_smoke_report.get("passed"))
            observed_sha = str(staging_smoke_report.get("observed_sha") or "")
            sha_matches = bool(cleaned_sha) and observed_sha.startswith(cleaned_sha[:12])
            checks.append(
                GateCheck(
                    name="staging_smoke_verified",
                    passed=smoke_passed and sha_matches,
                    detail=(
                        f"staging smoke passed on {observed_sha[:12]}"
                        if smoke_passed and sha_matches
                        else (
                            f"staging smoke passed={smoke_passed}, "
                            f"observed_sha={observed_sha!r} vs expected {cleaned_sha[:12]!r}"
                        )
                    ),
                )
            )

    if env_vars is not None:
        config_report = validate_environment_config(target_environment, env_vars)
        checks.extend(config_report.checks)

    return PromotionGateReport(
        target_environment=target_environment,
        passed=all(check.passed for check in checks),
        checks=tuple(checks),
    )
