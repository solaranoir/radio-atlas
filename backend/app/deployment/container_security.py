"""Trivy container scan policy evaluator (Phase 5 Story 4.4, #211)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any


@dataclass(frozen=True)
class AllowlistEntry:
    cve_id: str
    reason: str
    expires_on: date


@dataclass(frozen=True)
class ContainerScanPolicy:
    max_critical: int = 0
    max_high: int = 0
    ignore_unfixed: bool = True
    allowlist: tuple[AllowlistEntry, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContainerScanPolicy:
        entries = tuple(
            AllowlistEntry(
                cve_id=str(item["cve_id"]).strip(),
                reason=str(item["reason"]).strip(),
                expires_on=date.fromisoformat(str(item["expires_on"])),
            )
            for item in data.get("allowlist", ())
        )
        return cls(
            max_critical=int(data.get("max_critical", 0)),
            max_high=int(data.get("max_high", 0)),
            ignore_unfixed=bool(data.get("ignore_unfixed", True)),
            allowlist=entries,
        )


@dataclass(frozen=True)
class VulnerabilityFinding:
    cve_id: str
    severity: str
    package: str
    installed_version: str
    fixed_version: str | None
    target: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "cve_id": self.cve_id,
            "severity": self.severity,
            "package": self.package,
            "installed_version": self.installed_version,
            "fixed_version": self.fixed_version,
            "target": self.target,
        }


@dataclass(frozen=True)
class ContainerScanEvaluation:
    image: str
    passed: bool
    counts: dict[str, int]
    expired_allowlist_cves: tuple[str, ...]
    blocking_findings: tuple[VulnerabilityFinding, ...]
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "image": self.image,
            "passed": self.passed,
            "counts": dict(self.counts),
            "expired_allowlist_cves": list(self.expired_allowlist_cves),
            "blocking_findings": [f.as_dict() for f in self.blocking_findings],
            "reasons": list(self.reasons),
        }


def evaluate_trivy_report(
    report: Mapping[str, Any],
    policy: ContainerScanPolicy,
    *,
    image_name: str = "unknown",
    today: date | None = None,
) -> ContainerScanEvaluation:
    """Evaluate a Trivy JSON report against vulnerability thresholds and allowlist expiry."""

    current_day = today or datetime.now(UTC).date()
    active_allowlist: set[str] = set()
    expired_allowlist: list[str] = []

    for entry in policy.allowlist:
        if entry.expires_on < current_day:
            expired_allowlist.append(entry.cve_id)
        else:
            active_allowlist.add(entry.cve_id)

    counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0, "UNKNOWN": 0}
    blocking: list[VulnerabilityFinding] = []

    for result in report.get("Results") or ():
        target = str(result.get("Target") or "")
        for vuln in result.get("Vulnerabilities") or ():
            cve_id = str(vuln.get("VulnerabilityID") or "")
            severity = str(vuln.get("Severity") or "UNKNOWN").upper()
            fixed_version = vuln.get("FixedVersion")
            if policy.ignore_unfixed and not fixed_version:
                continue
            if cve_id in active_allowlist:
                continue
            counts[severity] = counts.get(severity, 0) + 1
            if severity in ("CRITICAL", "HIGH"):
                blocking.append(
                    VulnerabilityFinding(
                        cve_id=cve_id,
                        severity=severity,
                        package=str(vuln.get("PkgName") or ""),
                        installed_version=str(vuln.get("InstalledVersion") or ""),
                        fixed_version=str(fixed_version) if fixed_version else None,
                        target=target,
                    )
                )

    reasons: list[str] = []
    if expired_allowlist:
        reasons.append(f"expired allowlist entries: {', '.join(sorted(expired_allowlist))}")
    if counts["CRITICAL"] > policy.max_critical:
        reasons.append(f"CRITICAL count {counts['CRITICAL']} exceeds limit {policy.max_critical}")
    if counts["HIGH"] > policy.max_high:
        reasons.append(f"HIGH count {counts['HIGH']} exceeds limit {policy.max_high}")

    return ContainerScanEvaluation(
        image=image_name,
        passed=not reasons,
        counts=counts,
        expired_allowlist_cves=tuple(sorted(expired_allowlist)),
        blocking_findings=tuple(blocking),
        reasons=tuple(reasons),
    )
