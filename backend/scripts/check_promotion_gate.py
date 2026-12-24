"""CLI gate checker for staging and production environment promotion (Story 3.3, #204)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, cast

from app.deployment.promotion import EnvironmentName, evaluate_promotion_gate


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Radio Atlas promotion gates.")
    parser.add_argument(
        "--target-environment",
        required=True,
        choices=("staging", "production"),
    )
    parser.add_argument("--git-sha", required=True)
    parser.add_argument("--ci-passed", action="store_true", help="Mark CI status as passed.")
    parser.add_argument(
        "--staging-smoke-report",
        type=Path,
        default=None,
        help="Path to staging smoke report JSON (required for production).",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional env file to validate environment-specific configuration.",
    )
    args = parser.parse_args(argv)

    smoke_payload: dict[str, Any] | None = None
    if args.staging_smoke_report is not None and args.staging_smoke_report.exists():
        smoke_payload = json.loads(args.staging_smoke_report.read_text(encoding="utf-8"))

    env_vars = _parse_env_file(args.env_file) if args.env_file is not None else None

    report = evaluate_promotion_gate(
        target_environment=cast(EnvironmentName, args.target_environment),
        git_sha=args.git_sha,
        ci_passed=args.ci_passed,
        staging_smoke_report=smoke_payload,
        env_vars=env_vars,
    )
    print(json.dumps(report.as_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
