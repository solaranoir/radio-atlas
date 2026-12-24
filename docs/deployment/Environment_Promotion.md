# Environment Promotion Workflow (Phase 5 Story 3.3)

> Tracking issue: `#204` (part of Phase 5 Epic 3 `#201`)

## Environments Overview

| Environment | Render Blueprint | Env Template | AI Provider | Retention | Auto-Deploy |
| --- | --- | --- | --- | --- | --- |
| **Staging** | `render.staging.yaml` | `infra/environments/staging.env.example` | `mock` | `1` day (`15 GB` DB) | Automatic after `Backend CI` passes on `main` (`.github/workflows/deploy.yml`) |
| **Production** | `render.yaml` | `infra/environments/production.env.example` | Configured per Render secret | `3` days (`35 GB` DB) | Promoted explicitly via `.github/workflows/promote.yml` after staging smoke + approval |

## Promotion Flow

```mermaid
flowchart LR
    PR["Pull Request"] --> CI["Backend CI + Frontend CI + Security"]
    CI --> Main["Merge to main"]
    Main --> Staging["Auto-Deploy to Staging (deploy.yml)"]
    Staging --> Smoke["Post-Deploy Smoke + /version SHA check"]
    Smoke --> Gate["Promotion Gate (check_promotion_gate.py)"]
    Gate --> Approval["GitHub Environment 'production' Approval"]
    Approval --> Prod["Deploy to Production (promote.yml)"]
    Prod --> ProdSmoke["Production Smoke Check"]
```

## One-Time GitHub Environments Setup

In **GitHub → Settings → Environments**, configure two environments:

1. **`staging`**
   - Deployment branches: `main` only.
   - Variables: `DEPLOY_TARGET_URL` (staging API URL).
   - Secrets: `RENDER_DEPLOY_HOOK_URL`, `DEPLOY_WEBHOOK_URL` (optional), `RADIO_ATLAS_METRICS_TOKEN` (optional).
2. **`production`**
   - Protection rules: **Required reviewers** (at least 1 maintainer), optional 5-minute wait timer, deployment branches `main` only.
   - Repository variables: `STAGING_TARGET_URL` (used by `promote.yml` to verify staging is running the exact commit before promoting).
   - Environment variables: `DEPLOY_TARGET_URL` (production API URL).
   - Environment secrets: `RENDER_DEPLOY_HOOK_URL`, `RENDER_API_KEY`, `RENDER_SERVICE_ID`, `DEPLOY_WEBHOOK_URL` (optional), `RADIO_ATLAS_METRICS_TOKEN`.

## Promoting a Release

1. Confirm staging auto-deploy succeeded and `/version` matches the target `main` SHA.
2. Open **Actions → Promote Release → Run workflow**:
   - `git_ref`: commit SHA (or `main`)
   - `target_environment`: `production`
   - `dry_run`: `false` (use `true` to test gate validation without deploying)
3. `verify-promotion-gates` verifies live staging `/health` and `/version` match the commit and runs `scripts/check_promotion_gate.py`.
4. Approve the `production` deployment in GitHub Environments when prompted.
5. `promote` triggers Render, runs post-deploy smoke checks, and posts the outcome notification.
