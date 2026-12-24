# Backend Performance Baselines (Phase 5 Epic 5)

> Tracking issues: `#218` (Story 5.5) and `#213` (Phase 5 Epic 5: Backend Performance Optimization)
> Raw measured artifact: [`backend/benchmarks/results/phase5-performance.json`](../../backend/benchmarks/results/phase5-performance.json)

## Reproducing the Benchmarks

```bash
cd backend
RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test@localhost:5432/test \
  python -m scripts.run_perf_benchmarks --output benchmarks/results/phase5-performance.json
```

Automated regression tests enforcing target budgets run on every PR via:

```bash
cd backend
pytest tests/unit/performance -q
```

## Before-and-After Performance Comparison

All measurements below were captured directly by `backend/scripts/run_perf_benchmarks.py` on the final Phase 5 Epic 5 branch (`phase-5-story-5-5-performance-benchmarks`):

| Area | Workload | Before (Story 5.1 Baseline) | After (Stories 5.2–5.4) | Improvement | Target Budget |
| --- | --- | ---: | ---: | ---: | --- |
| **API Response Cache** (`/api/v1/statistics/bands`) | 60 dashboard requests across 6 presets (`20 ms` simulated DB query) | `35.16 ms` p50 · `60` DB queries | `10.65 ms` p50 · `6` DB queries (`90.0%` hit rate) | **3.30× faster p50**, **90.0% fewer DB queries** | Hit rate `>= 90%`, DB query reduction `>= 90%` |
| **SQLAlchemy Session Creation** (`create_session()`) | 500 session create+close iterations | `0.195 ms` mean (`0.161 ms` p50) | `0.021 ms` mean (`0.016 ms` p50) | **9.29× faster** | Cached `sessionmaker` singleton |
| **NOAA SWPC Polling** (`NOAAProvider.fetch()`) | 6 SWPC endpoints @ `40 ms` simulated RTT | `253.06 ms` sequential (`598 B` sample payload) | `51.63 ms` cold / `51.29 ms` warm (`6/6` HTTP `304`, `0 B` body) | **4.90× faster**, **100% body bypass on `304`** | `>= 2.5×` speedup + `304` support |
| **Multi-Band Forecasts** (`GET /api/v1/forecasts/bands`) | 6 cold bands @ `25 ms` history load | `197.58 ms` serial | `97.11 ms` bounded concurrent (`Semaphore(4)`) | **2.03× faster** | Bounded `<= 4` concurrent loads |
| **Settled QSO Stories** (`QSOStoryService.story_for()`) | 20 repeat reads @ `10 ms` simulated DB read | `10.40 ms` p50 · `21` repo reads | `0.033 ms` p50 · `1` repo read | **315.15× faster p50**, **95.2% fewer repo reads** | In-memory LRU (`max=256`) |
| **ORM Redundant Indexes** (`Base.metadata`) | Full schema prefix audit | `5` redundant leftmost-prefix B-tree indexes | `0` redundant indexes | **5 indexes dropped** (migration `e7f1b4c2a8d9`) | `0` redundant indexes |
| **Render Postgres Pool Ceiling** (`render.yaml`) | Combined `radio-atlas-api` + `radio-atlas-ingestion` | Unbounded defaults (`5+10` × 2 = `30`) | `4+2` (API) + `2+2` (worker) = **`10` max connections** | **67% lower max connection ceiling** | `<= 10` connections on `0.1c-256mb` DB |
| **Ingestion & Live Rollups** | 5,000 synthetic `SpotObservation` records | `~2M` dedup keys/s, `~7.5 µs/spot` | `2,104,339` dedup spots/s (`2.38 ms`), `7.33 µs/spot` (`36.63 ms`) | Maintained high throughput | `>= 10,000` spots/s, `< 500 µs/spot` |

## Production Resource Guardrails (Render)

- **API (`radio-atlas-api`, `0.5c-512mb`)**:
  - `RADIO_ATLAS_DB_POOL_SIZE=4`, `RADIO_ATLAS_DB_MAX_OVERFLOW=2`, `RADIO_ATLAS_DB_POOL_PRE_PING=true`, `RADIO_ATLAS_DB_POOL_RECYCLE_SECONDS=1800`, `RADIO_ATLAS_DB_SLOW_QUERY_MS=500`.
  - Bounded in-memory response cache (`RADIO_ATLAS_RESPONSE_CACHE_ENABLED=true`, `RADIO_ATLAS_RESPONSE_CACHE_MAX_ENTRIES=1024`) with opt-in Redis (`RADIO_ATLAS_REDIS_URL`) if horizontally scaled beyond one instance.
  - Settled QSO story LRU cache (`256` entries) and bounded forecast concurrency (`4` in-flight loads).
- **Ingestion & Analytics Worker (`radio-atlas-ingestion`, `0.5c-512mb`)**:
  - `RADIO_ATLAS_DB_POOL_SIZE=2`, `RADIO_ATLAS_DB_MAX_OVERFLOW=2`.
  - Concurrent 6-feed NOAA polling with `ETag` / `Last-Modified` (`304 Not Modified`) conditional caching.
  - Opt-in hourly-to-daily rollup path (`RADIO_ATLAS_DAILY_FROM_HOURLY_ENABLED=true`) ready when daily raw-spot aggregation approaches the 90-minute `SLOW_RUN_SECONDS` threshold (`#128`).
  - Worker import isolation verified by `tests/unit/ingestion/test_worker_imports.py` (`app.performance` never imports `app.ai`).
