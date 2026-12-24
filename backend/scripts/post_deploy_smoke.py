"""CLI runner for post-deploy smoke tests (Story 3.2, #203).

Usage:
    cd backend
    python -m scripts.post_deploy_smoke --base-url https://staging.example.com --expected-sha <sha>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from app.deployment.smoke import run_post_deploy_smoke


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Radio Atlas post-deploy smoke tests.")
    parser.add_argument("--base-url", required=True, help="Target deployed API base URL.")
    parser.add_argument("--expected-sha", default=None, help="Expected git SHA from /version.")
    parser.add_argument(
        "--metrics-token",
        default=os.environ.get("RADIO_ATLAS_METRICS_TOKEN") or None,
        help="Optional Bearer token for /metrics.",
    )
    parser.add_argument("--max-attempts", type=int, default=5)
    parser.add_argument("--retry-delay-seconds", type=float, default=3.0)
    parser.add_argument("--timeout-seconds", type=float, default=10.0)
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON report output.")
    args = parser.parse_args(argv)

    report = run_post_deploy_smoke(
        args.base_url,
        expected_sha=args.expected_sha,
        metrics_token=args.metrics_token,
        timeout_seconds=args.timeout_seconds,
        max_attempts=args.max_attempts,
        retry_delay_seconds=args.retry_delay_seconds,
    )
    rendered = json.dumps(report.as_dict(), indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
