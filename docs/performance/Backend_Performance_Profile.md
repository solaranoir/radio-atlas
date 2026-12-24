# Backend Performance Profile & Optimization Priorities

Phase 5 Story 5.1 (#214; part of Epic 5 #213). Combines live profiling measurements
from [`backend/scripts/profile_backend.py`](../../backend/scripts/profile_backend.py)
with Render-constrained PostgreSQL load baselines from
[`backend/docs/testing/Load_Test_Baselines.md`](../../backend/docs/testing/Load_Test_Baselines.md)
to rank backend bottlenecks and guide Stories 5.2–5.5.

---

## 1. Profiling Methodology

- **Profiling toolkit**: [`backend/app/performance/profiler.py`](../../backend/app/performance/profiler.py)
  provides latency percentile summarization, `cProfile` hotspot extraction,
  SQLAlchemy `before_cursor_execute` / `after_cursor_execute` query profiling
  (slow-query capture + N+1 repeat detection), and automated ORM redundant-index
  auditing (`audit_redundant_indexes`).
- **Offline baseline command**:
  ```sh
  cd backend
  RADIO_ATLAS_LOG_LEVEL=ERROR \
    RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test@localhost:5432/test \
    python -m scripts.profile_backend
  ```
- **Production constraints** (`render.yaml`, `docs/deployment/Render.md`):
  - `radio-atlas-api`: `0.5c-512mb`, single uvicorn process
  - `radio-atlas-ingestion`: `0.5c-512mb`, single worker process
  - `radio-atlas-db`: `0.1c-256mb` PostgreSQL, 35 GB disk (`SpotStorageGuard` at 30 GB)

---

## 2. Measured Baselines (2026-12-24)

### API Dispatch Overhead (ASGI / Middleware Stack)

| Endpoint | Samples | p50 | p95 | max | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `GET /health` | 60 | `12.8 ms` | `16.1 ms` | `140.6 ms` | Includes tracing, request-id, metrics middleware |
| `GET /metrics` | 60 | `12.3 ms` | `14.9 ms` | `17.3 ms` | Skips tracing/metrics self-instrumentation |
| `POST /api/v1/observability/rum` | 60 | `14.1 ms` | `16.0 ms` | `17.5 ms` | Pydantic validation + Prometheus histogram update |

### Production-Sized Database & Endpoint Baselines (`Load_Test_Baselines.md`)

| Workload (0.1c-256mb Postgres) | Current Measurement | Target | Status |
| --- | --- | --- | --- |
| Statistics dashboard (5 users, all presets) | `p50 1.4 s / p95 2.9 s` | `p95 ≤ 2.0 s` | Contended on 0.1 CPU (7d/30d) |
| Statistics dashboard (10 users, all presets) | `p50 2.7 s / p95 7.8 s` | `p95 ≤ 2.0 s` | Contended on 0.1 CPU |
| Replay 60× × 5 sessions | `p50 1.07 s / p95 1.26 s` | `p95 ≤ 1.5 s` | Healthy (after #126) |
| Daily rollup (12.7M spots/day) | `~101 min` | `≤ 2 h` (headroom shrinking) | Needs hourly-rollup path (#128) |
| Retention delete (full day) | `~25 min` (8,500 spots/s) | `≤ 60 min` | Healthy |

### Ingestion, Rollup & Session Hot Paths

| Component | Baseline Measurement | Finding |
| --- | --- | --- |
| `NOAAProvider.fetch()` (6 feeds @ 60 ms RTT each) | **`363.4 ms` p50** (`6 × RTT`) | Feeds fetched sequentially one by one; no `ETag`/`If-Modified-Since` caching |
| `observation_key()` deduplication (5,000 spots) | `3.11 ms` (`1.6M spots/s`) | Not CPU-bound |
| `LiveRollups.add()` (5,000 spots) | `36.82 ms` (`7.36 µs/spot`) | Healthy against 500 spots/s peak |
| `create_session()` (500 calls) | `0.201 ms` mean (`4.97 ms` max) | Constructs a new `sessionmaker(...)` on every call; default pool (`5 + 10 = 15` conns/service) lacks `pool_pre_ping` & `pool_recycle` |

### Automated ORM Index Audit (`audit_redundant_indexes`)

Five non-unique B-tree indexes are strict leftmost prefixes of existing wider
unique/composite indexes and consume disk space, `shared_buffers`, and write
IOPS with zero query-plan benefit:

| Table | Redundant Index | Covered By |
| --- | --- | --- |
| `analytics_station_hourly` (4M+ rows, 1.1 GB) | `ix_analytics_station_hourly_bucket_start (bucket_start)` | `uq_analytics_station_hourly_bucket_callsign_direction (bucket_start, callsign, direction)` |
| `analytics_station_daily` (720k rows, 190 MB) | `ix_analytics_station_daily_bucket_start (bucket_start)` | `uq_analytics_station_daily_bucket_callsign_direction (bucket_start, callsign, direction)` |
| `analytics_band_hourly` | `ix_analytics_band_hourly_bucket_start (bucket_start)` | `uq_analytics_band_hourly_bucket_band_mode (bucket_start, band, mode)` |
| `analytics_band_daily` | `ix_analytics_band_daily_bucket_start (bucket_start)` | `uq_analytics_band_daily_bucket_band_mode (bucket_start, band, mode)` |
| `solar_conditions` | `ix_solar_conditions_observation_type (observation_type)` | `ix_solar_conditions_type_observed_at (observation_type, observed_at)` |

---

## 3. Prioritized Optimization Plan (Stories 5.2–5.5)

| Priority | Story | Target Bottleneck | Planned Fix |
| --- | --- | --- | --- |
| **P0** | Story 5.2 (#215) | DB connection pool exhaustion & stale sockets on 256 MB Postgres | Tune pool bounds (`pool_size`, `max_overflow`, `pool_pre_ping`, `pool_recycle`), cache `sessionmaker`, add SQL slow-query logging |
| **P0** | Story 5.2 (#215) | Redundant B-tree indexes on growing rollup & solar tables | Reversible Alembic migration dropping the 5 redundant leftmost-prefix indexes |
| **P0** | Story 5.3 (#216) | 5–10 user dashboard CPU contention on `/statistics/*`, `/solar-conditions`, `/timeline` | Bounded in-memory LRU+TTL cache (zero extra Render spend by default) + opt-in Redis backend (`RADIO_ATLAS_REDIS_URL`) with namespace/rollup invalidation & Prometheus hit-rate metrics |
| **P1** | Story 5.4 (#217) | Sequential 6-feed NOAA polling (`6 × RTT`) | Concurrent `asyncio.gather` polling + HTTP `ETag`/`If-Modified-Since` conditional cache + tuned `httpx.Limits` |
| **P1** | Story 5.4 (#217) | ~101-minute raw-spot daily rollup (#128) | Optional daily-from-hourly rollup aggregation path (falling back to raw spots if any hour is missing) + zero-copy upsert prep |
| **P2** | Story 5.4 (#217) | Serial multi-target forecast fetches & repeat settled QSO Story DB lookups | Bounded concurrent forecast target evaluation + bounded LRU read-through cache for settled QSO Stories |
| **P1** | Story 5.5 (#218) | Regression prevention & before/after proof | Automated performance benchmark harness, before/after comparison report, and CI regression tests |
