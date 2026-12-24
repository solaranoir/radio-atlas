"""CLI verifier for full-stack containerized deployment (Story 4.5, #212)."""

from __future__ import annotations

import argparse
import json
import sys

from app.deployment.container_verify import verify_container_stack


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify running Radio Atlas container stack.")
    parser.add_argument("--frontend-url", default="http://127.0.0.1:8080")
    parser.add_argument("--expected-sha", default=None)
    parser.add_argument("--max-attempts", type=int, default=6)
    parser.add_argument("--retry-delay-seconds", type=float, default=3.0)
    args = parser.parse_args(argv)

    report = verify_container_stack(
        args.frontend_url,
        expected_sha=args.expected_sha,
        max_attempts=args.max_attempts,
        retry_delay_seconds=args.retry_delay_seconds,
    )
    print(json.dumps(report.as_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
