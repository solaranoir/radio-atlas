# Container Build & Deployment Verification (Phase 5 Story 4.5)

> Tracking issues: `#212` (Story 4.5) and `#207` (Phase 5 Epic 4: Containerization and Docker Packaging)

## Automated CI Verification (`.github/workflows/containers.yml`)

Every change to Dockerfiles, Compose files, Nginx configs, or package manifests runs the end-to-end `container-e2e` job on GitHub Actions:

1. **Image builds & hardening**: Builds both `backend/Dockerfile` (`target: runtime`) and `frontend/Dockerfile` (`target: runtime`) with BuildKit + GHA caching, verifies non-root UIDs (`10001` / `101`), confirms `pytest` and `/opt/venv/bin/pip` are absent from backend `runtime`, runs `nginx -t`, and enforces size budgets (`backend <= 400 MB`, `frontend <= 80 MB`).
2. **Clean-environment startup**: Starts `db`, `migrate`, `api`, and `frontend` via `docker-compose.prod.yml` from an empty volume and waits for `migrate` to exit `0` and all services to report `healthy`.
3. **Service-to-service connectivity & isolation**: Executes `python -m scripts.verify_container_stack` against `http://127.0.0.1:8080` to verify SPA HTML + security headers, `/nginx-health`, proxied `/health` (`frontend → api`), proxied `/version` matching the built commit SHA, and proxied `/api/v1/solar-conditions?limit=1` (`frontend → api → db`), while confirming `db` exposes zero host ports.
4. **Volume persistence across restarts**: Writes a marker row into `radio_atlas_pgdata` via Postgres, runs `docker compose restart db api`, confirms the marker survives intact, and re-verifies HTTP connectivity.

## Running Locally

```bash
# 1. Start from a clean environment
cp infra/environments/docker-prod.env.example .env.local-prod
docker compose --env-file .env.local-prod -f docker-compose.prod.yml down -v
docker compose --env-file .env.local-prod -f docker-compose.prod.yml up -d --build --wait db migrate api frontend

# 2. Verify full-stack connectivity
cd backend
python -m scripts.verify_container_stack --frontend-url http://127.0.0.1:8080

# 3. Verify image size and build benchmarks
python -m scripts.benchmark_docker_images --measure-cold

# 4. Run container unit tests
RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test@localhost:5432/test \
  pytest tests/unit/containers -q
```

## Related Docs
- [Container_Packaging.md](./Container_Packaging.md) — Multi-stage Dockerfiles and BuildKit optimizations
- [Production_Orchestration.md](./Production_Orchestration.md) — Production Compose networking, volumes, and secrets
- [Container_Security.md](./Container_Security.md) — Trivy scanning thresholds and remediation SLAs
