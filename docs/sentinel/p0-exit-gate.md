# P0 Cross-Repository Exit Gate Checklist (`DISC-004-C` / #249 & `ionosphere-sentinel#4`)

## Source Revisions Under Review

- **`solaranoir/ionosphere-sentinel`:** `main` (PR `#31`, PR `#32`, PR `#33` merged — covers `#3`, `#5`, `#6`, and P1 core implementation `#7`–`#23`, `#26`)
- **`solaranoir/radio-atlas`:** `da1a72ad6750778c43be4b510d5c73703dc6a8b8` + this P0 discovery PR (covers `#242`, `#243`, `#244`, `#245`, `#246`, `#247`, `#248`)

## P0 Evidence Summary

| Story / Task | Repo & Issue | Deliverable | Status |
| --- | --- | --- | --- |
| `DISC-001` Inventory Atlas integration surfaces | `radio-atlas#242` (`#243`, `#244`) | `docs/sentinel/p0-integration-inventory.md` | Ready for review |
| `DISC-002-A` Run Sentinel baseline | `ionosphere-sentinel#3` | `docs/baseline-report.md` (merged in PR `#31`) | Complete |
| `DISC-002-B` Run Atlas backend baseline | `radio-atlas#245` | `docs/sentinel/p0-backend-baseline.md` (1,402 unit tests, ruff, mypy clean) | Ready for review |
| `DISC-003` Operational baseline & rollback | `radio-atlas#246` (`#247`, `#248`) | `docs/sentinel/p0-operational-baseline.md` | Ready for review |
| `DISC-004-A` Health & temporal contract ADR | `ionosphere-sentinel#5` | `docs/adr/0001-health-and-temporal-contract.md` (merged in PR `#32`) | Closed / Accepted |
| `DISC-004-B` Retry & distribution ADR | `ionosphere-sentinel#6` | `docs/adr/0002-retry-and-package-compatibility.md` (merged in PR `#33`) | Closed / Accepted |

## Explicit Non-Production Guarantee & Assigned Blockers
- **Production changes in P0:** None. All Atlas P0 artifacts live under `docs/sentinel/` (outside Render `backend/**` and `frontend/**` deploy triggers).
- **Assigned blockers for P2 staging (do not block P1 dev pin `#250`):**
  1. Confirm staging Render Postgres vs. local Docker Compose staging target and run a backup/restore rehearsal before P2 migrations (`#248`).
  2. Assign rollback owner before P2 production enablement (`#248`).

## Human Approval Record (To Be Completed on Merge / Gate Sign-off)
- [ ] P0 discovery artifacts and cross-repo ADRs approved (`ionosphere-sentinel#4`, `radio-atlas#249`).
- [ ] Approved to bump `ionosphere-sentinel` to `0.2.0a1`, tag immutable prerelease `v0.2.0a1` (`ionosphere-sentinel#24`), and open Atlas dev pin PR (`radio-atlas#250`).
