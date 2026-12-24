"""CLI runner for automated or manual Render rollbacks (Story 3.4, #205)."""

from __future__ import annotations

import argparse
import json
import os
import sys

from app.deployment.rollback import execute_render_rollback


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Execute a Radio Atlas Render rollback.")
    parser.add_argument("--environment", required=True, choices=("staging", "production"))
    parser.add_argument(
        "--service-id",
        default=os.environ.get("RENDER_SERVICE_ID", ""),
    )
    parser.add_argument(
        "--target-deploy-id",
        default=os.environ.get("PREVIOUS_DEPLOY_ID", ""),
    )
    parser.add_argument("--reason", default="post-deploy smoke failure")
    parser.add_argument("--expected-previous-sha", default=None)
    parser.add_argument(
        "--verify-base-url",
        default=os.environ.get("DEPLOY_TARGET_URL") or None,
    )
    parser.add_argument(
        "--metrics-token",
        default=os.environ.get("RADIO_ATLAS_METRICS_TOKEN") or None,
    )
    parser.add_argument(
        "--webhook-url",
        default=os.environ.get("DEPLOY_WEBHOOK_URL") or None,
    )
    parser.add_argument("--workflow-url", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    result = execute_render_rollback(
        environment=args.environment,
        service_id=args.service_id,
        target_deploy_id=args.target_deploy_id,
        api_key=os.environ.get("RENDER_API_KEY") or None,
        reason=args.reason,
        expected_previous_sha=args.expected_previous_sha,
        verify_base_url=args.verify_base_url,
        metrics_token=args.metrics_token,
        webhook_url=args.webhook_url,
        workflow_url=args.workflow_url,
        dry_run=args.dry_run,
    )
    print(json.dumps(result.as_dict(), indent=2))
    return 0 if (result.triggered and result.verified) else 1


if __name__ == "__main__":
    sys.exit(main())
