# CI/CD Pipeline Hardening (Phase 5 Epic 3)

> Tracking epic: `#201` (Stories 3.1–3.5: `#202`–`#206`)

## Continuous Integration Architecture (Story 3.1)

Every pull request and push to `main` is validated by three least-privilege GitHub Actions workflows (`permissions: contents: read`), each using `concurrency` cancellation to avoid wasted runner minutes on rapid pushes:

| Workflow | File | Jobs | Gates & Optimizations |
| --- | --- | --- | --- |
| **Backend CI** | `.github/workflows/ci.yml` | `lint-typecheck-security` (parallel) + `test` (Postgres 16) | Pip cache (`pyproject.toml`), Ruff lint + format, Bandit-equivalent static security (`ruff check app --select S --ignore S101,S311`), strict `mypy`, `alembic upgrade head`, `pytest --cov=app --cov-fail-under=85`, coverage XML artifact, wheel validation |
| **Frontend CI** | `.github/workflows/frontend.yml` | `checks` + `e2e` (Playwright) | npm cache in both jobs, ESLint, `tsc -b && vite build`, Vitest 85% coverage gate (`npm run test:ci`), `npm audit --omit=dev --audit-level=high`, Playwright E2E |
| **Security & Dependency Scanning** | `.github/workflows/security.yml` | `workflow-policy`, `python-security`, `frontend-audit` | Workflow least-privilege policy audit, `pip-audit` JSON artifact, Ruff `S` static security, `npm audit --omit=dev --audit-level=high`, weekly Monday 07:23 UTC scheduled sweep |
| **Live Service Tests** | `.github/workflows/live-tests.yml` | `live` (daily scheduled + manual) | Isolated from PR CI so upstream NOAA/PSK outages never block merges; pip cache + concurrency guard |

## Running the CI Gates Locally

```bash
# Backend static, security, typecheck, and coverage checks
cd backend
ruff check .
ruff format --check .
ruff check app --select S --ignore S101,S311
mypy .
RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:radio_atlas_dev@localhost:5432/radio_atlas_replay_test \
  pytest --cov=app --cov-fail-under=85

# Frontend checks and production dependency audit
cd frontend
npm run lint
npm run build
npm run test:ci
npm audit --omit=dev --audit-level=high
```
