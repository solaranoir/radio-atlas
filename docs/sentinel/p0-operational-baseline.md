# Radio Atlas Operational Baseline, Budgets & Rollback (`DISC-003` / #246, #247, #248)

- **Repository:** `solaranoir/radio-atlas`
- **Source Evidence:** `render.yaml`, `backend/app/config.py`, `backend/app/ingestion/{scheduler,psk_reporter,storage_guard}.py`, `docs/deployment/Render.md`
- **Related Issues:** `#246` (`DISC-003`), `#247` (`DISC-003-A`), `#248` (`DISC-003-B`)

---

## 1. Cadence & Capacity Inventory (`DISC-003-A` / #247)

### Configured Values vs. Measured Production Values

| Surface | Configured Value (`render.yaml` / code) | Measured Value (`docs/deployment/Render.md`, Nov–Dec 2026) | Gap / Pending Evidence |
| --- | --- | --- | --- |
| **NOAA polling interval** | `NOAA_INTERVAL_SECONDS = 300` (5 min) | 6 sub-feeds per poll (`SolarWind`, `SolarMagneticField`, `AuroraForecast`, `KpIndex`, `SolarFlux`, `SunspotNumber`). Aurora keeps latest payload only (previous history used `3.4 GB`). | Per-subfeed observed age distribution & HTTP latency percentiles pending P2 staging telemetry. |
| **PSK Reporter MQTT stream** | 15 topics in `render.yaml` (`20m, 10m, 12m, 15m, 17m` × `FT8, FT4, CW`); `batch_size=100`, `flush_seconds=1.0`, `PSK_REPORTER_RESTART_DELAY_SECONDS=30`. | ~240 spots/s (~12.7M spots/day, range 11.5–15.8M/day) on subscribed 5 bands vs. ~470 spots/s all-band sample; ~220 bytes/spot with indexes (~2.6 GB/day). | Quiet-stream duration distribution (distinguishing low HF activity from silent broker stall) not yet measured. |
| **Spot retention & storage guard** | `RADIO_ATLAS_SPOT_RETENTION_DAYS = 3` (app default 14); `RADIO_ATLAS_SPOT_STORAGE_LIMIT_GB = 30` on `35 GB` Postgres disk; guard check every `60.0s`. | 3 full days + today peaks at ~10.5 GB raw spots. Nov 2026 saw 3 disk-full suspensions prior to hourly-transaction retention & 5-band scope. | Real steady-state growth of `analytics_station_hourly` / `daily` (never deleted) not yet measured. |
| **Rollup & retention schedule** | Shared `heavy_jobs` lock: live hourly write `:10`, hourly refresh `:15`, spot retention `:40`, daily rollup `02:00 UTC`. | Peak live-rollup hour (~952k spots) uses ~80 MB worker RAM (+10–26 MB write spike) on `512 MB` worker; raw-spot hourly scan takes 2–3.5 min on `0.1c-256mb` Postgres. | Sentinel worker memory overhead & DB write latency impact to be measured in P2 staging before production rollout. |
| **API & DB compute limits** | API `0.5c-512mb`, Worker `0.5c-512mb`, Postgres `0.1c-256mb` (`35 GB` disk), `max_parallel_workers_per_gather=0`, API statement timeout `30s`. | Dec 5, 2026 rapid deploys triggered Postgres OOM (`signal 9`, recovered ~10s) prior to `buildFilter` & startup-scan removal. | Baseline API p95 latency for `/health` and `/api/v1/timeline` under normal load pending staging metrics. |

### Quiet-Stream Ambiguity & Proposed Initial Sentinel Policies (Subject to P2 Staging Validation)

- **Quiet-stream ambiguity:** When MQTT remains connected (`PipelineStage.TRANSPORT = REACHABLE`) during quiet HF conditions, zero spots arrive. Sentinel MUST NOT mark `TRANSPORT` unavailable solely from spot silence; transport health reflects MQTT connection/keepalive status, while observation recency is tracked separately via `Freshness` + `ReasonCode.QUIET_STREAM`.
- **Proposed P2 Freshness & Heartbeat Defaults (Provisional — confirm against P2 staging metrics):**
  - `noaa:solar_wind` / `noaa:mag_field`: `max_age_seconds = 1800` (30 min), `max_future_skew_seconds = 5`
  - `noaa:aurora_forecast`: `max_age_seconds = 5400` (90 min, evaluated on observation/generation time only)
  - `noaa:kp_index`: `max_age_seconds = 21600` (6 hr)
  - `noaa:solar_flux` / `noaa:sunspot_number`: `max_age_seconds = 172800` (48 hr)
  - `psk:mqtt_stream` commit/transport heartbeat: `HeartbeatPolicy(max_heartbeat_age_seconds=180)` (3× 60s check cadence)
- **Proposed P2 Sentinel Database Storage Budget:**
  - Hard budget cap: **<= 50 MB total** across all Sentinel tables (< 0.2% of the 35 GB disk).
  - `instrument_health_current`: ~10–20 rows (upserted in place).
  - `instrument_health_events`: transition-only logging (coalesce repeated identical failures; no raw payloads; 30-day retention).
  - `instrument_health_hourly`: ~10–20 rows/hour (~175k rows/year; tiny footprint).

---

## 2. Staging, Migrations, Distribution & Rollback (`DISC-003-B` / #248)

### Verified Procedures (From Repository Configuration)
1. **Migration Command:** `alembic upgrade head` (executed automatically by Render `preDeployCommand` on `radio-atlas-api` before traffic cutover, and locally via `docker-compose.replay-tests.yml`). All P2 Sentinel migrations MUST be strictly **additive** (new tables/nullable columns only) so rolling back application code never requires destructive schema downgrades while writers run.
2. **Deploy Isolation (`render.yaml` `buildFilter`):**
   - Docs-only merges (`docs/**`) do NOT trigger `radio-atlas-api` or `radio-atlas-ingestion` redeploys.
   - Worker deploys (`backend/**` excluding `app/ai`, `docs`, `tests`, `benchmarks`, `scripts`) should be performed outside peak HF hours (`13:00–17:00 UTC`) to minimize lost in-memory live rollup hours.
3. **Sentinel Dependency Distribution (Approved ADR 0002 Option A):**
   - Pin `ionosphere-sentinel` in `backend/pyproject.toml` (dev optional-dependencies first for `SEN-005-C` / `#250`) using an immutable GitHub Release tag/commit SHA (`ionosphere-sentinel @ git+https://github.com/solaranoir/ionosphere-sentinel.git@<sha-or-tag>`) or release wheel URL + verified SHA-256 hash.
4. **Feature-Flagged Rollout & Rollback Path (P2–P3):**
   - Proposed flags (default `false`): `RADIO_ATLAS_SENTINEL_COLLECTION_ENABLED`, `RADIO_ATLAS_SENTINEL_UI_ENABLED`, `RADIO_ATLAS_SENTINEL_QUALITY_SHADOW_ENABLED`, `RADIO_ATLAS_SENTINEL_QUALITY_ENFORCE_ENABLED`.
   - **Rollback order:** Disable UI flag → disable Sentinel collection flag → redeploy prior compatible API/worker commit → retain additive Sentinel tables until planned cleanup. Never downgrade Alembic schema while newer writers are active.

### Explicit Blockers Requiring Human / Operator Confirmation Before P2 Staging Rollout
- **Staging environment & Render credentials:** No separate staging Blueprint or Render dashboard credentials are present in the repository or accessible from this session. Confirm whether a dedicated staging Render service + Postgres instance will be provisioned or if Docker Compose (`docker-compose.replay-tests.yml`) serves as local pre-production staging.
- **Backup / restore rehearsal proof:** Render Postgres backup/restore rehearsal must be executed by the operator with Render dashboard access prior to applying P2 migrations in staging/production.
- **Named rollback owner:** Record operator/owner sign-off in `docs/sentinel/p0-exit-gate.md` (`#249`).
