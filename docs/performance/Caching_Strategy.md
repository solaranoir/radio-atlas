# Backend Caching Strategy

Phase 5 Story 5.3 (#216; part of Epic 5 #213). Reduces repeated PostgreSQL
rollup and solar-condition queries on Render's `0.1c-256mb` database while
honoring issue #116's cost constraint (zero mandatory Redis spend on a
single-instance API).

---

## 1. Cached Endpoints & TTL Policy

Configured in [`backend/app/performance/caching/manager.py`](../../backend/app/performance/caching/manager.py)
and served via `response_cache_middleware` ([`backend/app/api/middleware.py`](../../backend/app/api/middleware.py)):

| Endpoint | Namespace | Default TTL | Rationale |
| --- | --- | ---: | --- |
| `GET /api/v1/statistics/bands` | `statistics` | `300 s` | Rollup-backed dashboard presets (`24h`/`7d`/`30d`) contended at 5–10 concurrent users |
| `GET /api/v1/statistics/stations` | `statistics` | `300 s` | Shared top-15 leaderboard queries across visitors |
| `GET /api/v1/statistics/solar-correlation` | `statistics` | `300 s` | Joins hourly/daily band rollups with NOAA Kp/flux series |
| `GET /api/v1/solar-conditions` | `solar_conditions` | `60 s` | NOAA updates at 1–5 minute cadence; safe 60 s cache absorbs burst traffic |
| `GET /api/v1/timeline` | `timeline` | `120 s` | Full-history timeline scrubber density buckets change slowly |

Forecasts retain their dedicated rollup-aligned `ForecastCache`
(`backend/app/forecast/cache.py`), and QSO Stories remain cached permanently in
PostgreSQL (`qso_stories`) per ADR-011.

---

## 2. Backend Selection (Zero-Cost Default vs Opt-In Redis)

- **Default (`RADIO_ATLAS_REDIS_URL=""`)**: uses thread-safe bounded
  `MemoryTTLCache` (`max_entries=1024`). Ideal for Render's single-instance
  `radio-atlas-api` service—sub-millisecond hits with **\$0 extra Render spend**.
- **Multi-replica opt-in (`RADIO_ATLAS_REDIS_URL=redis://...`)**: installs
  `pip install -e ".[redis]"` and activates `RedisCacheBackend` behind the same
  `CacheBackend` protocol. All Redis errors fail open to PostgreSQL so a cache
  outage never causes API 5xx responses.
- **Local Redis testing**: `docker compose --profile cache up -d redis`.

---

## 3. Invalidation & Observability

- **Canonical keys**: SHA-256 over `(path, sorted(query_items))` prefixed by
  `v<epoch>:<namespace>:`.
- **O(1) namespace invalidation**: `app.state.response_cache.invalidate_namespace("statistics")`
  increments the namespace epoch without scanning keys.
- **Client bypass**: requests sending `Cache-Control: no-cache` bypass the cache
  (`X-Cache: BYPASS`). Only HTTP `200` `GET` responses are stored.
- **Headers & metrics**: every cacheable response emits `X-Cache: HIT|MISS|BYPASS`
  and `Cache-Control: public, max-age=<ttl>`, and increments Prometheus counter
  `radio_atlas_cache_operations_total{namespace, outcome}`.
