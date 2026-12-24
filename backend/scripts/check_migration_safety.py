"""CLI checker verifying Alembic migration rollback safety (Story 3.4, #205)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.deployment.migrations_safety import audit_migrations_directory

DEFAULT_VERSIONS_DIR = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Alembic migration rollback safety.")
    parser.add_argument(
        "--versions-dir",
        type=Path,
        default=DEFAULT_VERSIONS_DIR,
        help="Path to Alembic versions directory.",
    )
    args = parser.parse_args(argv)
    report = audit_migrations_directory(args.versions_dir)
    print(json.dumps(report.as_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
