# Container Packaging & Production Dockerfiles (Phase 5 Epic 4)

> Tracking epic: `#207` (Stories 4.1–4.5: `#208`–`#212`)

## Production Images (Story 4.1)

| Service | Dockerfile | Base Images (Pinned) | Default Stage | Runtime User & Port | Healthcheck |
| --- | --- | --- | --- | --- | --- |
| **Backend** (`api` & `worker`) | `backend/Dockerfile` | `python:3.12.16-slim-bookworm` | `runtime` | `appuser` (UID `10001`), port `8000` | `GET http://127.0.0.1:${PORT:-8000}/health` |
| **Frontend** (`nginx` SPA) | `frontend/Dockerfile` | `node:24.14.0-alpine3.22` → `nginxinc/nginx-unprivileged:1.27.5-alpine3.21` | `runtime` | UID `101` (`nginx`), port `8080` | `GET http://127.0.0.1:8080/nginx-health` |

### Key Design Choices
- **Multi-stage builds**:
  - `backend/Dockerfile` installs production dependencies into an isolated `/opt/venv` in `builder`, keeps dev/test tooling (`pytest`, `mypy`, `ruff`) confined to the optional `dev` target (used by `docker-compose.replay-tests.yml` and `docker-compose.loadtest.yml`), and copies only `/opt/venv`, `app/`, `migrations/`, `alembic.ini`, and `scripts/start-api.sh` into `runtime`.
  - `frontend/Dockerfile` compiles static assets with `npm ci && npm run build` in `builder` and copies only `dist/` plus hardened `frontend/nginx.conf` into `nginxinc/nginx-unprivileged`.
- **Immutable OCI build metadata**: Both images embed `BUILD_VERSION`, `GIT_SHA`, and `BUILD_TIME` as OCI labels (`org.opencontainers.image.*`).
- **Least privilege**: Both runtime containers run as non-root users with no floating `:latest` tags.

## Building Locally

```bash
# Production backend image (default runtime target)
docker build \
  --file backend/Dockerfile \
  --build-arg BUILD_VERSION="0.1.0+local" \
  --build-arg GIT_SHA="$(git rev-parse --short HEAD)" \
  --build-arg BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --tag radio-atlas-backend:local \
  backend

# Production frontend image
docker build \
  --file frontend/Dockerfile \
  --build-arg VITE_API_BASE_URL="" \
  --tag radio-atlas-frontend:local \
  frontend
```

## Image Size & Build Performance Optimizations (Story 4.2)

- **BuildKit cache mounts** (`# syntax=docker/dockerfile:1.7`):
  - Backend uses `--mount=type=cache,target=/root/.cache/pip` so wheel downloads survive across rebuilds without bloating layers.
  - Frontend uses `--mount=type=cache,target=/root/.npm` with `npm ci --prefer-offline --no-audit --no-fund` and selective source `COPY` (`public/`, `src/`, configs) so doc/test edits never bust Vite compilation layers.
- **Layer & bloat reduction**:
  - Backend's `prod-venv` intermediate stage uninstalls `pip`/`setuptools`/`wheel` and deletes `__pycache__`/`*.pyc` before copying into `runtime`.
  - Backend's `runtime` stage uses `COPY --chown=appuser:appuser` and `COPY --chmod=0755` instead of a trailing `RUN chown -R`, avoiding duplicate filesystem layers.
  - Tightened `backend/.dockerignore` and `frontend/.dockerignore` exclude tests, docs, benchmarks, and coverage reports from build contexts.
- **CI layer caching**: `.github/workflows/deploy.yml` uses `docker/setup-buildx-action@v3` + `docker/build-push-action@v6` with scoped GitHub Actions caches (`type=gha,scope=backend` and `type=gha,scope=frontend`).
- **Size budgets & benchmarking**:
  - Budgets: Backend `runtime` `<= 400 MB`, Frontend `runtime` `<= 80 MB`.
  - Run `cd backend && python -m scripts.benchmark_docker_images --measure-cold` locally (or in CI) to measure cold/warm build times, layer counts, and sizes against these budgets.

