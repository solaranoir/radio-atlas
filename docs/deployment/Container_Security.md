# Container Security Scanning & Remediation Policy (Phase 5 Story 4.4)

> Tracking issue: `#211` (part of Phase 5 Epic 4 `#207`)

## Automated Scanning Pipeline

`.github/workflows/container-security.yml` builds both production `runtime` images (`backend/Dockerfile` and `frontend/Dockerfile`) and scans them with **Trivy** (`aquasecurity/trivy-action@v0.36.0`) on:
- Every PR and push to `main` touching Dockerfiles, Nginx configs, dependency manifests, or the scan policy.
- A weekly scheduled scan every Monday at `07:45 UTC`.
- Manual `workflow_dispatch`.

Both Trivy JSON reports are uploaded as 14-day workflow artifacts and evaluated by `python -m scripts.check_container_scan` against `infra/security/container-scan-policy.json`.

## Vulnerability Thresholds & Remediation SLAs

| Severity | Blocking Threshold (Fixable CVEs) | Target Remediation SLA |
| --- | :---: | --- |
| **CRITICAL** | `0` (`max_critical: 0`) | **24 hours** |
| **HIGH** | `0` (`max_high: 0`) | **7 days** |
| **MEDIUM** | Advisory (tracked in artifact) | **30 days** |
| **LOW** | Advisory (tracked in artifact) | **90 days** |

- **Unfixed upstream CVEs** (`ignore_unfixed: true`): vulnerabilities with no upstream fix available do not break PR CI, but are monitored on weekly scans and remediated once a patched OS or library release lands.
- **Proactive base-image patching**: `backend/Dockerfile` runs `apt-get upgrade -y --no-install-recommends` and `frontend/Dockerfile` runs `apk upgrade --no-cache` during image builds so OS security patches are applied automatically even before upstream base tags are rebuilt.

## Remediation Process for Flagged Issues

1. **Inspect the artifact**: Download `container-trivy-reports` from the workflow run (or run `trivy image --ignore-unfixed radio-atlas-backend:scan` locally).
2. **Patch the source**:
   - **OS package CVE**: Bump the pinned base image tag (`python:3.12.x-slim-bookworm` or `nginxinc/nginx-unprivileged:1.27.x-alpine3.21`) and rebuild without cache.
   - **Python / Node dependency CVE**: Upgrade the affected dependency in `backend/pyproject.toml` or `frontend/package-lock.json` and re-run `pip-audit` / `npm audit`.
3. **Temporary allowlist (last resort only)**: If a fixable `HIGH` CVE is a confirmed false positive or blocked by an upstream breaking change, add a time-boxed entry to `infra/security/container-scan-policy.json`:
   ```json
   {
     "cve_id": "CVE-2026-XXXXX",
     "reason": "Mitigated by ...; tracking upgrade in #NNN",
     "expires_on": "2027-01-15"
   }
   ```
   Expired allowlist entries automatically fail CI so temporary exceptions cannot linger indefinitely.
