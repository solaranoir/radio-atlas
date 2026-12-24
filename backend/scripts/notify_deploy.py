"""CLI runner for structured deployment notifications (Story 3.2, #203)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import cast

from app.deployment.notifications import (
    DeploymentEvent,
    DeploymentEventKind,
    send_deployment_notification,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a Radio Atlas deployment notification.")
    parser.add_argument(
        "--event",
        required=True,
        choices=(
            "deploy_started",
            "deploy_succeeded",
            "deploy_failed",
            "rollback_triggered",
            "rollback_succeeded",
            "rollback_failed",
        ),
    )
    parser.add_argument("--environment", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--git-sha", required=True)
    parser.add_argument("--actor", default=os.environ.get("GITHUB_ACTOR", "github-actions"))
    parser.add_argument("--workflow-url", default="")
    parser.add_argument("--summary", default="")
    parser.add_argument(
        "--webhook-url",
        default=os.environ.get("DEPLOY_WEBHOOK_URL", ""),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if webhook delivery fails.",
    )
    args = parser.parse_args(argv)

    event = DeploymentEvent(
        event=cast(DeploymentEventKind, args.event),
        environment=args.environment,
        version=args.version,
        git_sha=args.git_sha,
        actor=args.actor,
        workflow_url=args.workflow_url,
        summary=args.summary,
    )
    result = send_deployment_notification(event, webhook_url=args.webhook_url or None)
    print(json.dumps(result.as_dict(), indent=2))
    if args.strict and result.status == "failed":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
