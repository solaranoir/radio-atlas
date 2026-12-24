# Rollback Procedures (Phase 5 Story 3.4)

> Tracking issue: `#205` (part of Phase 5 Epic 3 `#201`)

## 1. Automated Rollback Triggers

In `.github/workflows/deploy.yml`, if `scripts/post_deploy_smoke.py` fails after a deployment (HTTP non-200 on `/health`, `/version`, `/metrics`, `/api/v1/solar-conditions`, or commit SHA mismatch), the workflow automatically invokes `scripts/trigger_rollback.py` when `RENDER_API_KEY`, `RENDER_SERVICE_ID`, and `LAST_KNOWN_GOOD_DEPLOY_ID` are configured for that environment:

1. Emits a `rollback_triggered` notification.
2. Calls Render's Rollback API (`POST https://api.render.com/v1/services/{serviceId}/deploys/{deployId}/rollback`).
3. Re-runs `scripts/post_deploy_smoke.py` against the rolled-back service.
4. Emits `rollback_succeeded` or `rollback_failed`.

## 2. Database Migration Rollback Safety Policy

Every pull request runs `python -m scripts.check_migration_safety` in **Backend CI** (`.github/workflows/ci.yml`), verifying:
- Single linear Alembic head (no accidental branch heads).
- Every revision defines a non-empty `downgrade()` function.
- `upgrade()` contains no unannotated destructive operations (`op.drop_table`, `op.drop_column`) that would break an older application container after rolling back.

> **Expand-and-contract rule**: When removing a column or table, deploy code that stops reading/writing it first, then drop the schema object in a later release annotated with `# rollback-safe: unused since <version>`.

## 3. Manual Rollback Runbook

### Option A — GitHub Actions One-Click Rollback (Recommended)

1. Identify the last known-good Render deploy ID (`dep-...`) from Render Dashboard → Service → Events.
2. Open **GitHub Actions → Rollback Release → Run workflow**:
   - `target_environment`: `staging` or `production`
   - `target_deploy_id`: `dep-...`
   - `expected_previous_sha`: previous healthy commit SHA (optional)
   - `reason`: brief incident summary
3. Approve the environment prompt (for `production`) and confirm `rollback_succeeded` + passing `/health` and `/version`.

### Option B — Render Dashboard Direct Rollback

1. Open the Render service (`radio-atlas-api` and/or `radio-atlas-ingestion`).
2. Select the last healthy deploy in **Events** and click **Rollback to this deploy**.
3. Verify `GET /health` and `GET /version` match the previous commit.

### Option C — Reverting a Schema Migration (Only When Required)

Application rollbacks should normally NOT require a database downgrade because expand-and-contract migrations remain backward-compatible. If a schema downgrade is explicitly required:

```bash
# Run from a Render Shell on radio-atlas-api (or authenticated admin tunnel)
alembic current
alembic downgrade -1
alembic current
```

## 4. Simulated Failed-Deploy Drill

Verify rollback logic locally without touching Render:

```bash
cd backend
python -m scripts.check_migration_safety
python -m scripts.trigger_rollback \
  --environment staging \
  --service-id srv-demo \
  --target-deploy-id dep-previous-good \
  --reason "Simulated failed deploy drill" \
  --dry-run
```
