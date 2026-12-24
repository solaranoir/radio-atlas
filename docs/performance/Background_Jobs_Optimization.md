# Background Jobs, Ingestion & AI Pipeline Optimization (Phase 5 Story 5.4)

> Tracking issue: `#217` (part of Phase 5 Epic 5 `#213`)

## Summary of Changes

1. **Concurrent NOAA SWPC Polling + Conditional HTTP Caching (`304 Not Modified`)**
   - `backend/app/providers/noaa.py` (`NOAAProvider.fetch`): replaced sequential `await` calls across the 6 SWPC endpoints (`f107_cm_flux`, `planetary_k_index_1m`, `swpc_observed_ssn`, `ovation_aurora_latest`, `rtsw_mag_1m`, `rtsw_wind_1m`) with `asyncio.gather(...)`, preserving deterministic observation ordering and error behavior while reducing wall-clock poll latency from `~6 × RTT` to `~1 × max(RTT)`.
   - `backend/app/services/http.py` (`JsonHttpClient`):
     - Configured connection pool limits (`DEFAULT_HTTP_LIMITS`: 10 keep-alive, 20 max connections) on owned `httpx.AsyncClient` instances so concurrent polls reuse TLS connections safely.
     - Added opt-in bounded LRU conditional HTTP caching (`conditional_cache=True`, enabled by default on `NOAAProvider`'s owned client). Responses carrying `ETag` or `Last-Modified` are revalidated via `If-None-Match` / `If-Modified-Since`; `304 Not Modified` responses return the cached payload without downloading or re-parsing JSON bodies.

2. **Hourly-to-Daily Analytics Rollup Path (`#128`)**
   - `backend/app/analytics/aggregation/queries.py`: added `build_daily_band_from_hourly_query`, `build_daily_station_from_hourly_query`, and `count_hourly_band_buckets`.
   - `backend/app/analytics/aggregation/jobs.py`: added `run_daily_aggregation_from_hourly`, which aggregates `analytics_band_hourly` and `analytics_station_hourly` into daily rollups when all 24 hourly buckets exist for the UTC day, and falls back transparently to raw-spot `run_daily_aggregation` if any hour is missing.
   - `backend/app/config.py` & `backend/app/analytics/aggregation/runtime.py`: gated behind `RADIO_ATLAS_DAILY_FROM_HOURLY_ENABLED` (default `false` to preserve exact distinct-callsign raw-spot semantics until operators opt in when daily raw-spot rollups approach the 90-minute `SLOW_RUN_SECONDS` threshold).
   - **Metric semantics note**: `observation_count`, `snr_sample_count`, `snr_min_db`, `snr_max_db`, and sample-weighted `snr_avg_db` are exact; daily `unique_sender_count`, `unique_receiver_count`, and `unique_counterparty_count` use `MAX(hourly_distinct)` (exact lower bound) because hourly rollups do not store callsign sketches.

3. **Bounded Concurrent Forecast Evaluation**
   - `backend/app/api/routes/forecasts.py` (`run`): evaluates multi-band forecast targets concurrently using `asyncio.Semaphore(FORECAST_CONCURRENCY_LIMIT)` (`4`) and `asyncio.gather(...)` while preserving exact response ordering, `APIError(422)` request-error propagation, and per-target `unavailable` fallback handling.
   - Prevents connection-pool starvation on Render's `0.1c-256mb` Postgres (pool size 4 + overflow 2) while accelerating multi-band cold requests by up to ~3–4×.

4. **In-Memory LRU Cache for Settled QSO Stories**
   - `backend/app/ai/stories/service.py` (`QSOStoryService`): added a bounded LRU read-through cache (`DEFAULT_SETTLED_STORY_CACHE_SIZE = 256`, enabled in `get_story_service()`) keyed by `(subject_key, template_ref, model)` and `story_id`.
   - Settled stories are immutable after `settles_at(subject)`, so repeat visitor requests avoid both Postgres reads and LLM calls. Explicit `regenerate=True` immediately evicts the cached entry and caches the newly generated settled story.

## Job Concurrency & Scheduling Review

- **Worker (`radio-atlas-ingestion`, `0.5c-512mb`)**:
  - Live hourly rollups (`run_live_rollup_flushes`, every 60s) commit one hour at a time on a worker thread via `asyncio.to_thread(...)`, keeping the MQTT event loop responsive without holding `heavy_jobs`.
  - Heavy DB jobs (`aggregation.hourly`, `aggregation.daily`, and `spot_retention`) share a single `asyncio.Lock` (`heavy_jobs`) so they never contend for the 0.1 CPU Postgres instance simultaneously.
  - NOAA polling (`NOAAProvider.fetch`) runs every 15 minutes with concurrent HTTP fetches and HTTP 304 conditional caching, completing in ~1× network RTT with minimal CPU and memory overhead.
  - Worker pool (`RADIO_ATLAS_DB_POOL_SIZE=2`, `MAX_OVERFLOW=2`) combined with API pool (`4 + 2`) stays safely within 10 connections on Postgres.

## Verification

- `backend/tests/unit/performance/test_jobs_and_ingestion_perf.py` verifies:
  - HTTP `ETag` / `Last-Modified` → `304 Not Modified` caching and LRU eviction.
  - Concurrent 6-feed NOAA fetching with deterministic observation order.
  - Daily-from-hourly SQL compilation, automatic fallback when `< 24` hourly buckets exist, and `RADIO_ATLAS_DAILY_FROM_HOURLY_ENABLED` config wiring.
  - Bounded concurrent multi-band forecast execution (`<= 4` concurrent loads) with order preservation.
  - Settled QSO story LRU cache hits and `regenerate=True` invalidation.
