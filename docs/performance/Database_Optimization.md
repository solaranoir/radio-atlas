# Database Performance Optimization

Phase 5 Story 5.2 (#215; part of Epic 5 #213). Tunes PostgreSQL connection
pooling for Render's `0.1c-256mb` / 35 GB database plan, eliminates five
redundant leftmost-prefix B-tree indexes, caches the SQLAlchemy `sessionmaker`,
and adds structured slow-query visibility.

---

## 1. Connection Pooling & Session Lifecycle

Configured in [`backend/app/infrastructure/database/session.py`](../../backend/app/infrastructure/database/session.py)
and [`backend/app/config.py`](../../backend/app/config.py):

| Setting | Default | Render API (`render.yaml`) | Render Worker (`render.yaml`) | Why |
| --- | --- | --- | --- | --- |
| `RADIO_ATLAS_DB_POOL_SIZE` | `5` | `4` | `2` | Keeps combined steady-state connections ≤ 6 on 256 MB Postgres |
| `RADIO_ATLAS_DB_MAX_OVERFLOW` | `5` | `2` | `2` | Caps peak combined connections at **10** (down from 30) |
| `RADIO_ATLAS_DB_POOL_TIMEOUT_SECONDS` | `30` | `30` | `30` | Fails fast instead of hanging requests indefinitely |
| `RADIO_ATLAS_DB_POOL_RECYCLE_SECONDS` | `1800` | `1800` | `1800` | Recycles idle sockets before network/NAT timeouts |
| `RADIO_ATLAS_DB_POOL_PRE_PING` | `true` | `true` | `true` | Transparently recovers from DB restarts without 500s |
| `RADIO_ATLAS_DB_SLOW_QUERY_MS` | `500` | `500` | `500` | Emits structured `slow_query` logs (SQL preview only, zero bound values) |

`get_session_factory()` is now `@lru_cache`d so `create_session()` reuses one
`sessionmaker` per process instead of constructing a new one on every DB call.

---

## 2. Redundant Index Cleanup (`e7f1b4c2a8d9`)

Alembic migration [`e7f1b4c2a8d9_drop_redundant_prefix_indexes.py`](../../backend/migrations/versions/e7f1b4c2a8d9_drop_redundant_prefix_indexes.py)
drops five non-unique single-column indexes that were strict leftmost prefixes
of existing unique or composite B-tree indexes:

- `solar_conditions`: `ix_solar_conditions_observation_type` (covered by `ix_solar_conditions_type_observed_at`)
- `analytics_band_hourly`: `ix_analytics_band_hourly_bucket_start` (covered by `uq_analytics_band_hourly_bucket_band_mode`)
- `analytics_band_daily`: `ix_analytics_band_daily_bucket_start` (covered by `uq_analytics_band_daily_bucket_band_mode`)
- `analytics_station_hourly`: `ix_analytics_station_hourly_bucket_start` (covered by `uq_analytics_station_hourly_bucket_callsign_direction`)
- `analytics_station_daily`: `ix_analytics_station_daily_bucket_start` (covered by `uq_analytics_station_daily_bucket_callsign_direction`)

`audit_redundant_indexes(Base.metadata)` is now enforced as empty (`[]`) in CI.

---

## 3. Rollup Write Efficiency

[`backend/app/analytics/aggregation/persistence.py`](../../backend/app/analytics/aggregation/persistence.py)
retains the memory-safe `1,000`-row upsert chunk ceiling (#125) while avoiding
redundant per-row `dict()` copies when preparing hourly/daily rollup batches.
