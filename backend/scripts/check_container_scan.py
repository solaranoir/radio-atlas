"""CLI evaluator checking Trivy container scan JSON against policy (Story 4.4, #211)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.deployment.container_security import ContainerScanPolicy, evaluate_trivy_report

DEFAULT_POLICY_PATH = (
    Path(__file__).resolve().parents[2] / "infra" / "security" / "container-scan-policy.json"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Trivy JSON report against scan policy.")
    parser.add_argument("--report", type=Path, required=True, help="Path to Trivy JSON report.")
    parser.add_argument("--image", default="unknown", help="Image label for output.")
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY_PATH)
    args = parser.parse_args(argv)

    policy_data = json.loads(args.policy.read_text(encoding="utf-8"))
    report_data = json.loads(args.report.read_text(encoding="utf-8"))
    evaluation = evaluate_trivy_report(
        report_data,
        ContainerScanPolicy.from_dict(policy_data),
        image_name=args.image,
    )
    print(json.dumps(evaluation.as_dict(), indent=2))
    return 0 if evaluation.passed else 1


if __name__ == "__main__":
    sys.exit(main())
