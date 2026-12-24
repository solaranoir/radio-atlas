# Production Container Orchestration (Phase 5 Story 4.3)

> Tracking issue: `#210` (part of Phase 5 Epic 4 `#207`)

## Architecture & Network Isolation

`docker-compose.prod.yml` orchestrates the full production stack with two isolated bridge networks and hardened non-root containers:

```mermaid
flowchart LR
    Client["Browser / TLS Proxy"] -->|":8080"| FE["frontend (nginx-unprivileged)"]
    subgraph frontend_net ["frontend_net (bridge)"]
        FE -->|"/api/*, /health, /version, /metrics"| API["api (uvicorn, non-root)"]
    end
    subgraph backend_net ["backend_net (internal: true)"]
        API --> DB["db (postgres:16.9-alpine)"]
        MIG["migrate (alembic upgrade head)"] --> DB
        WRK["worker (ingestion + rollups)"] --> DB
        API -.->|optional cache profile| RDS["redis (7.4-alpine)"]
    end
```

### Security & Reliability Properties
- **Network isolation**: `backend_net` is marked `internal: true`. `db` publishes **zero host ports** and is unreachable from `frontend` or the public network.
- **Deterministic startup**: `migrate` runs `alembic upgrade head` once after `db` is healthy; `api` and `worker` start only after `migrate` exits `0` (`condition: service_completed_successfully`).
- **Container hardening**: `api`, `worker`, `migrate`, and `frontend` run as non-root users with `read_only: true`, `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, bounded `tmpfs`, and resource ceilings matching Render (`0.5 CPU / 512 MB` per backend service, `256 MB` Postgres).
- **Persistent storage**: Named volumes `radio_atlas_pgdata` (`/var/lib/postgresql/data`) and optional `radio_atlas_redis_data` (`/data`) preserve data across container restarts and image upgrades.

## Secrets & Environment Management

1. Copy the template and lock down file permissions:
   ```bash
   cp infra/environments/docker-prod.env.example .env.prod
   chmod 600 .env.prod
   ```
2. Populate strong random values for `POSTGRES_PASSWORD` and `RADIO_ATLAS_METRICS_TOKEN` (`docker-compose.prod.yml` refuses to start if `POSTGRES_PASSWORD` is unset).
3. Start the production stack:
   ```bash
   docker compose --env-file .env.prod -f docker-compose.prod.yml up -d --build
   ```
4. Optional Redis profile for multi-replica API caching:
   ```bash
   # Set RADIO_ATLAS_REDIS_URL=redis://redis:6379/0 in .env.prod
   docker compose --env-file .env.prod -f docker-compose.prod.yml --profile cache up -d
   ```

## Volume Backup & Restore

```bash
# Logical backup from the internal Postgres container
docker compose --env-file .env.prod -f docker-compose.prod.yml exec -T db \
  pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > backup_$(date -u +%Y%m%dT%H%M%SZ).sql
```
