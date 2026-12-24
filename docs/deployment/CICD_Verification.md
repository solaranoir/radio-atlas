# CI/CD Pipeline Verification Guide (Phase 5 Story 3.5)

> Tracking issues: `#206` (Story 3.5) and `#201` (Phase 5 Epic 3: CI/CD Hardening)

## Verification Matrix

| Scenario | Verified Mechanism | Automated Coverage |
| --- | --- | --- |
| **Failing builds** | Unsafe Alembic migrations (`drop_table` in `upgrade`, empty `downgrade`, forked heads), failing CI (`--ci-passed` absent), `deploy.yml` `workflow_run.conclusion == 'success'` guard | `tests/unit/cicd/test_cicd_pipeline_e2e.py::test_failing_builds_block_ci_and_prevent_deployment` |
| **Deployment gating logic** | Staging → production promotion gate requires CI pass, matching staging `/version` SHA, passing staging smoke report, and compliant production env config | `tests/unit/cicd/test_cicd_pipeline_e2e.py::test_deployment_gating_logic_from_staging_to_production` |
| **Rollback execution** | Post-deploy `/health` or `/version` failure triggers Render rollback API, verifies post-rollback recovery on previous SHA, and handles Render API errors + dry-run mode | `tests/unit/cicd/test_cicd_pipeline_e2e.py::test_rollback_execution_handles_success_failure_and_dry_run` |
| **Notification delivery** | All 6 lifecycle events (`deploy_started`, `deploy_succeeded`, `deploy_failed`, `rollback_triggered`, `rollback_succeeded`, `rollback_failed`), recursive secret redaction, HTTP error handling, and unset-webhook skip | `tests/unit/cicd/test_cicd_pipeline_e2e.py::test_notification_delivery_across_all_lifecycle_events_and_error_paths` |
| **Workflow hardening** | All 7 `.github/workflows/*.yml` files enforce explicit `permissions:`, `timeout-minutes:`, `concurrency:`, and forbid `write-all` | `tests/unit/cicd/test_cicd_pipeline_e2e.py::test_all_github_workflows_parse_and_enforce_hardening_policies` |

## Running the Verification Suite Locally

```bash
cd backend

# 1. Run all CI/CD unit & end-to-end simulation tests
RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test@localhost:5432/test \
  pytest tests/unit/cicd -q

# 2. Run the standalone end-to-end CI/CD verification drill CLI
python -m scripts.verify_cicd_pipeline

# 3. Audit Alembic migration rollback safety
python -m scripts.check_migration_safety
```

## Related Runbooks

- [CICD_Pipeline.md](./CICD_Pipeline.md) — CI gates, security scans, and continuous deployment
- [Environment_Promotion.md](./Environment_Promotion.md) — Staging & production environments and approval workflow
- [Rollback_Procedures.md](./Rollback_Procedures.md) — Automated & manual rollback runbook and migration safety policy
