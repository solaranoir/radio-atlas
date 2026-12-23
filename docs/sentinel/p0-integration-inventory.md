# Radio Atlas P0 Integration Surface Inventory (`DISC-001` / #242, #243, #244)

- **Repository:** `solaranoir/radio-atlas`
- **Baseline Commit SHA:** `da1a72ad6750778c43be4b510d5c73703dc6a8b8`
- **Related Issues:** `#241`, `#242`, `#243` (`DISC-001-A`), `#244` (`DISC-001-B`)
- **Cross-Repo Contracts:** `solaranoir/ionosphere-sentinel` ADR 0001 (`#5`, merged) and ADR 0002 (`#6`, merged)

---

## 1. Ingestion & Health Lifecycle (`DISC-001-A` / #243)

### Process & Deployment Boundary (`render.yaml`, `backend/app/main.py`, `backend/app/ingestion/worker.py`)
- **Production API (`radio-atlas-api`):** Runs FastAPI (`0.5c-512mb`) with `RADIO_ATLAS_INGESTION_ENABLED="false"` and `RADIO_ATLAS_AGGREGATION_ENABLED="false"`. `preDeployCommand` executes `alembic upgrade head`. `RADIO_ATLAS_DB_STATEMENT_TIMEOUT_SECONDS=30`.
- **Production Worker (`radio-atlas-ingestion`):** Single dedicated Docker worker (`0.5c-512mb`, `python -m app.ingestion.worker`) owning an `asyncio.TaskGroup` running:
  1. `run_ingestion_runtime(live_rollups)` (`app/ingestion/runtime.py`)
  2. `run_aggregation_runtime(live_rollups, heavy_jobs=heavy_jobs)` (`app/analytics/aggregation/runtime.py`)
  3. `run_replay_cleanup_runtime(ttl)` (`app/replay/session/expiry.py`)
  4. `run_retention_runtime(retention_days, heavy_jobs=heavy_jobs)` (`app/ingestion/retention.py`, when `retention_days > 0`)
- **Critical Gap Identified:** `app/health.py` holds `noaa_health` and `psk_reporter_health` as **in-process Python globals** (`ProviderHealth`). Because the API process disables ingestion, `/health`, `/health/noaa`, and `/health/psk-reporter` on the production API cannot observe worker-side ingestion state and always return `status: "unknown"`. Persisting Sentinel health records in PostgreSQL (P2 `ATLAS-103`) closes this process gap.

### Ingestion Pipeline Call Sites & Stage Semantics

| File | Responsibility | Current Health / Failure Behavior | Sentinel P2 Instrumentation Surface |
| --- | --- | --- | --- |
| `backend/app/health.py` | In-process `HealthStatus` (`unknown`, `healthy`, `unhealthy`) and `ProviderHealth` globals (`noaa_health`, `psk_reporter_health`). | Mutated in-process by `resilience.py` and `psk_reporter.py`. Invisible across processes. | Keep existing `/health` compatibility while adding persisted Sentinel health repository. |
| `backend/app/ingestion/runtime.py` | Instantiates `NOAAProvider`, `PSKReporterProvider`, and worker-lifetime `SpotStorageGuard`; ensures `providers` rows; launches `run_ingestion_schedules`. | One `SpotStorageGuard` spans reconnects so reconnects cannot clear a tripped guard. | Construct Sentinel emitter/recorder at worker lifetime; pass to NOAA, PSK, and rollup jobs without duplicating providers. |
| `backend/app/ingestion/scheduler.py` | `NOAA_INTERVAL_SECONDS = 300`; `PSK_REPORTER_RESTART_DELAY_SECONDS = 30`; constructs `DeadLetterQueue` and per-provider `CircuitBreaker`s. | Runs NOAA periodically and restarts PSK stream loop indefinitely on stop or `CircuitOpenError`. | Emit worker/scheduler heartbeat & circuit-open transitions (`PipelineStage.TRANSPORT` / `CONNECTIVITY`). |
| `backend/app/ingestion/resilience.py` | `retry_async` (3 attempts, 1s fixed delay, catches all `Exception` except `CancelledError`), `CircuitBreaker` (`failure_threshold=3`, `recovery_timeout_seconds=60.0`), `DeadLetterQueue`, `run_resilient_job`. | Absorbs final exceptions after updating `CircuitBreaker`, `DeadLetterQueue`, and in-process `ProviderHealth`; returns `None`. | Per ADR 0002, keep `resilience.py` untouched during P1–P2; observe failure/circuit outcomes without altering retry/breaker behavior. |
| `backend/app/ingestion/noaa.py` | `run_noaa_ingestion(session, provider)` fetches 6 NOAA SWPC feeds via `NOAAProvider.fetch()`, normalizes, deduplicates, persists, and commits in one transaction. | Any fetch/parse error aborts the poll; successful polls do not track per-subfeed freshness (`SolarWind`, `SolarMagneticField`, `KpIndex`, `SolarFlux`, `SunspotNumber`, `AuroraForecast`). | Emit per-subfeed `InstrumentHealth` (`noaa:solar_wind`, `noaa:mag_field`, `noaa:kp_index`, `noaa:solar_flux`, `noaa:sunspot_number`, `noaa:aurora_forecast`) using observation/generation time (never `AuroraForecast` forecast target time). |
| `backend/app/ingestion/psk_reporter.py` | `run_psk_reporter_ingestion(...)` streams MQTT spots (`batch_size=100`, `flush_seconds=1.0`, `SEEN_KEY_LIMIT=100_000`), shields DB thread write on cancellation, feeds `LiveRollups` only on commit. | **Silent drop under guard:** when `storage_guard.allows_writes(session)` returns `False`, `write_batch` rolls back and returns `False`, `flush()` clears the batch and returns **without** updating `psk_reporter_health`. Quiet periods emit no batches while MQTT stays connected. | Separate `PipelineStage.TRANSPORT` (MQTT connected), `PipelineStage.NORMALIZATION` (malformed message counts), `PipelineStage.STORAGE_GUARD` (`ReasonCode.STORAGE_GUARD_PAUSED`), and `PipelineStage.COMMIT` (last committed timestamp + counters). |
| `backend/app/ingestion/storage_guard.py` | `SpotStorageGuard` checks `pg_database_size(current_database())` at most every `60.0s`; trips when `size >= limit_gb * 1024**3`. | Once tripped, stays tripped until operator frees disk space (`DELETE` does not shrink table files). | Expose explicit paused state + database size ratio to Sentinel (`PipelineStage.STORAGE_GUARD`). |
| `backend/app/ingestion/persistence.py` | `persist_observation`, `persist_spot_batch`, `ensure_providers`; clears older `aurora` JSONB payloads (`LATEST_PAYLOAD_ONLY_TYPES`). | Uses PostgreSQL `ON CONFLICT DO NOTHING` for `solar_conditions`; bulk `insert(Spot)` for spot batches. | Track commit success/failure timestamps without adding extra per-spot writes. |

---

## 2. API, Migrations & Frontend Surface Inventory (`DISC-001-B` / #244)

### FastAPI Routes (`backend/app/main.py`, `backend/app/api/router.py`, `backend/app/api/routes/`)
- **Health routes (`/health` — mounted at root):**
  - `GET /health` (200 even when unhealthy; returns `ApplicationHealthResponse`)
  - `GET /health/noaa` (`ProviderHealthResponse`)
  - `GET /health/psk-reporter` (`ProviderHealthResponse`)
  - `GET /health/replay` (`ReplayHealthResponse`; returns `503` when unhealthy)
  - `GET /health/ai` (`AIHealthResponse`)
- **Versioned API routes (`/api/v1`):**
  - `anomalies`: 3 `GET` routes
  - `forecasts`: `GET /api/v1/forecasts/bands`, `GET /api/v1/forecasts/stations`
  - `observations`: 1 `GET` route
  - `qso_stories`: 2 `POST`, 1 `GET` routes
  - `replay`: `POST`, `GET`, `PATCH`, and `WS /api/v1/replay/sessions/{session_id}/stream`
  - `solar_conditions`: 1 `GET` route
  - `stations`: 1 `GET` route
  - `statistics`: 3 `GET` routes
  - `timeline`: 1 `GET` route
- **Error Envelope Convention (`backend/app/api/errors.py`):**
  - Standard JSON error structure: `{"error": {"code": "<machine_code>", "message": "<human_message>"}}` (plus `"details"` for `422 validation_error`, and `503 query_timeout` on `psycopg.errors.QueryCanceled`).
  - Future `/api/v1/sentinel/*` endpoints (P2 `ATLAS-104`) must adopt this exact envelope, UTC ISO-8601 timestamps, and `RADIO_ATLAS_DB_STATEMENT_TIMEOUT_SECONDS` compliance.

### Alembic Migrations (`backend/migrations/versions/`)
- **Total migrations:** `14`
- **Current single head:** `b8e3d1f5a7c2` (`b8e3d1f5a7c2_add_evaluation_results.py`, parent `a4f9c2e7b3d8`).
- No multiple-head divergence exists. P2 Sentinel schema tables (`instruments`, `instrument_health_current`, `instrument_health_events`, `instrument_health_hourly`, `data_quality_intervals`) will branch cleanly as additive migrations off `b8e3d1f5a7c2`.

### React Frontend Source (`frontend/src/`)
- **Source Access Gap Resolved:** Unlike the earlier saved-HTML-only brief snapshot, the complete React + TypeScript + Vite frontend source is present in `frontend/` (Node 24, ESLint, Vitest, Playwright E2E).
- **Navigation & Routing (`frontend/src/App.tsx`, `AppNav.tsx`, `appView.ts`):**
  - Hash-based view switcher (`useSyncExternalStore` on `hashchange`) with `AppView = "globe" | "statistics" | "forecasts"` (`#/`, `#/statistics`, `#/forecasts`).
  - P3 (`ATLAS-201`) can cleanly add `"sentinel"` (`#/sentinel`) to `AppView` / `AppNav` and add a compact quality badge to `frontend/src/globe/components/InformationPanel.tsx` without disturbing globe rendering, filters, reduced-motion hooks (`useReducedMotionPreference.ts`), or Statistics/Forecasts views.
- **Timeline `Failed to fetch` Note (`frontend/src/api/timeline.ts`):**
  - `fetchTimeline()` calls `new URL("/api/v1/timeline", API_BASE_URL)` where `API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000"`.
  - No live browser session against a deployed Render URL was executed during P0; a `"Failed to fetch"` message in a saved offline DOM snapshot occurs whenever the API origin is unreachable, CORS-rejected, or the local backend is not running. Per roadmap guidance, do not attribute historical timeline fetch failures to Sentinel; verify independently against a running API before P3 replay integration.
