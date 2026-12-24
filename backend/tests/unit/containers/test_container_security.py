"""Unit tests for Phase 5 Story 4.4 container security scanning and policy evaluation (#211)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from app.deployment.container_security import (
    AllowlistEntry,
    ContainerScanPolicy,
    evaluate_trivy_report,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
POLICY_PATH = REPO_ROOT / "infra" / "security" / "container-scan-policy.json"


def test_repo_container_scan_policy_enforces_zero_critical_and_high() -> None:
    policy_data = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    policy = ContainerScanPolicy.from_dict(policy_data)

    assert policy.max_critical == 0
    assert policy.max_high == 0
    assert policy.ignore_unfixed is True
    assert policy_data["remediation_sla_days"]["CRITICAL"] <= 1
    assert policy_data["remediation_sla_days"]["HIGH"] <= 7


def test_trivy_evaluator_blocks_fixable_critical_and_high_but_ignores_unfixed() -> None:
    policy = ContainerScanPolicy(max_critical=0, max_high=0, ignore_unfixed=True)
    trivy_report = {
        "Results": [
            {
                "Target": "radio-atlas-backend (debian 12)",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "CVE-2026-0001",
                        "PkgName": "openssl",
                        "InstalledVersion": "3.0.1",
                        "FixedVersion": "3.0.2",
                        "Severity": "HIGH",
                    },
                    {
                        "VulnerabilityID": "CVE-2026-0002",
                        "PkgName": "glibc",
                        "InstalledVersion": "2.36",
                        "Severity": "CRITICAL",
                    },
                    {
                        "VulnerabilityID": "CVE-2026-0003",
                        "PkgName": "zlib",
                        "InstalledVersion": "1.2",
                        "FixedVersion": "1.3",
                        "Severity": "MEDIUM",
                    },
                ],
            }
        ]
    }

    evaluation = evaluate_trivy_report(trivy_report, policy, image_name="radio-atlas-backend:scan")
    assert evaluation.passed is False
    assert evaluation.counts["HIGH"] == 1
    assert evaluation.counts["CRITICAL"] == 0
    assert evaluation.counts["MEDIUM"] == 1
    assert [f.cve_id for f in evaluation.blocking_findings] == ["CVE-2026-0001"]


def test_trivy_evaluator_respects_active_allowlist_and_fails_expired_entries() -> None:
    report = {
        "Results": [
            {
                "Target": "app",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "CVE-2026-9999",
                        "PkgName": "demo",
                        "InstalledVersion": "1.0",
                        "FixedVersion": "1.1",
                        "Severity": "HIGH",
                    }
                ],
            }
        ]
    }
    policy = ContainerScanPolicy(
        max_critical=0,
        max_high=0,
        allowlist=(
            AllowlistEntry(
                cve_id="CVE-2026-9999",
                reason="temporary mitigation",
                expires_on=date(2026, 12, 31),
            ),
        ),
    )

    before_expiry = evaluate_trivy_report(report, policy, today=date(2026, 12, 24))
    assert before_expiry.passed is True

    after_expiry = evaluate_trivy_report(report, policy, today=date(2027, 1, 2))
    assert after_expiry.passed is False
    assert "CVE-2026-9999" in after_expiry.expired_allowlist_cves


def test_container_security_workflow_scans_both_images_with_trivy() -> None:
    wf = (REPO_ROOT / ".github" / "workflows" / "container-security.yml").read_text(
        encoding="utf-8"
    )
    assert "aquasecurity/trivy-action@v0.36.0" in wf
    assert "radio-atlas-backend:scan" in wf
    assert "radio-atlas-frontend:scan" in wf
    assert "scripts.check_container_scan" in wf
    assert "permissions:" in wf
    assert "timeout-minutes:" in wf
    assert "concurrency:" in wf
