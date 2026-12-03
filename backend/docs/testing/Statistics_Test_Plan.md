# Statistics Engine Test Plan

Phase 3 Story 7.2. Covers the code that turns raw spots into statistics: the
hourly and daily rollups, raw-spot retention, and the statistics service and
API that read the rollups. The runtime flows are diagrammed in
[`Analytics_Replay_Sequence_Diagrams.md`](../../../docs/architecture/Analytics_Replay_Sequence_Diagrams.md#aggregation-pipeline).

## Scope

| Area | Code |
|---|---|
| Rollup queries and upserts | `app/analytics/aggregation/queries.py`, `persistence.py` |
| Rollup jobs and schedule | `app/analytics/aggregation/jobs.py`, `runtime.py`, `scheduler.py` |
| Raw-spot retention | `app/ingestion/retention.py` |
| Storage guard | `app/ingestion/storage_guard.py` |
| Metrics | `app/analytics/statistics/metrics.py` (activity, signal quality, baselines, correlation) |
| Service and cache | `app/analytics/statistics/service.py`, `queries.py`, `cache.py` |
| API | `app/api/routes/statistics.py`: `GET /api/v1/statistics/bands`, `/stations`, `/solar-correlation` |

Out of scope: anomaly baselines and scoring (see
[`Anomaly_Detection_Test_Plan.md`](./Anomaly_Detection_Test_Plan.md)), the timeline
endpoint (see [`Timeline_Test_Plan.md`](./Timeline_Test_Plan.md)) and the
dashboard UI (see [`Frontend_Integration_Test_Plan.md`](./Frontend_Integration_Test_Plan.md)).

## Risks

What would go wrong in production, and what guards against it:

| Risk | Consequence | Guarded by |
|---|---|---|
| Wrong bucket boundaries (inclusive end, local time) | Spots counted twice or in the wrong hour | Half-open UTC window tests; floor-to-hour/day tests |
| Rollups not idempotent | Reruns and lookbacks inflate counts | Rerun and late-arrival integration tests |
| Retention deletes spots before their day is rolled up | Permanent loss of history | Roll-up-then-delete, interrupted-deletion and failed-daily-step tests |
| Daily refresh re-aggregates a day retention is deleting | Rollups overwritten with lower counts | Advisory-lock and retention-marker tests |
| Retention falls behind volume | Disk fills, database suspended (November 2026) | Per-hour commits tested; volume itself is not testable in CI (see Gaps) |
| Bind-parameter limit on large upserts | Rollup job fails on busy hours | Chunking unit test and an integration upsert beyond the limit |
| Wrong weighting of SNR or correlation | Misleading dashboard figures | Metric unit tests with hand-computed values |
| Job failure takes down the worker | Ingestion stops too | Failure-is-logged-not-raised tests for every job |

## Test inventory

### Rollups

| Requirement | Tests |
|---|---|
| Band rollups group by hour or day, band and mode; exclude null bands; half-open window | `tests/unit/analytics/aggregation/test_queries.py` |
| Station rollups by sender and receiver identity | `test_queries.py` (sender, receiver, daily) |
| Jobs run the band and both station queries; backfill and incremental refresh cover each completed bucket | `tests/unit/analytics/aggregation/test_jobs.py` |
| Daily refresh skips days retention has rolled up; day lock uses the UTC day number | `test_jobs.py` |
| Upserts stay under the bind-parameter limit | `test_persistence_chunking.py`; integration `tests/integration/analytics/test_aggregation_bind_limit.py` |
| Accurate persisted metrics, idempotent reruns, late-arriving spots update the bucket, multi-bucket backfill, null-band handling | `tests/integration/analytics/test_aggregation.py` |
| Scheduler starts hourly and daily jobs; jobs commit; a failure is rolled back, logged and not raised | `test_scheduler.py`, `test_runtime.py` |

### Retention and storage guard

| Requirement | Tests |
|---|---|
| Cutoff is the start of the day `retention_days` ago; non-positive arguments rejected | `tests/unit/ingestion/test_retention.py` |
| Roll up, then delete only expired days; the timeline still reaches the rolled-up history | `tests/integration/test_spot_retention.py` |
| Idempotent reruns; late spots for a retained day are deleted without re-aggregating | `test_spot_retention.py` |
| Interrupted deletion resumes without undercounting | `test_spot_retention.py` |
| Hours already rolled up are kept; each hour commits, so they survive a failed daily step | `test_spot_retention.py` |
| Job logs and swallows failures; runtime waits, then repeats in a thread | `test_retention.py` |
| Guard is off at limit 0, pauses at the limit and logs once, checks at most once per interval, resumes below the limit | `tests/unit/ingestion/test_storage_guard.py` |
| Ingestion drops batches while the guard blocks and stores them when it allows | `tests/unit/ingestion/test_psk_reporter.py` |

### Metrics, service and API

| Requirement | Tests |
|---|---|
| Signal quality, band and station activity, baselines (missing buckets count as zero), Pearson correlation (undefined for one pair or zero variance), SNR weighted by sample count | `tests/unit/analytics/statistics/test_metrics.py` |
| Band series matches per-bucket statistics; solar correlation pairs matching buckets only, combines radio rows per bucket, lists points oldest first | `tests/unit/analytics/statistics/test_service.py` |
| Cache hit, miss, TTL, malformed entries recomputed | `test_cache.py`, `test_service.py` |
| Service reads persisted band and station rollups, averages solar values by hour, ranks busiest stations, computes from seeded history | `tests/integration/analytics/test_statistics.py` |
| API: empty range is 200; filters forwarded; serialization; invalid range and limit rejected; callsign overrides limit; directions combined per callsign | `tests/unit/api/test_statistics.py` |

## Gaps

Known limits of the current tests. None blocks the acceptance criterion; each
is a candidate for later work.

- **No HTTP-level integration test.** The statistics service is tested against
  PostgreSQL and the routes are tested with a mocked service, but no test goes
  from seeded spots through rollups to an API response.
- **Volume is not tested.** At production volume (about 1 million spots an
  hour) one hourly rollup took 139–569 s on the 0.1 CPU database. CI uses small
  synthetic data, so a slow query plan would not fail any test. Computing
  rollups as spots arrive (#110) removes most of this risk.
- **The Redis cache is not on any API path.** Only the single-bucket
  `get_band_statistics` uses it; the endpoints call the series, station and
  correlation methods. Cache tests therefore cover code the API does not
  currently run.
- **The storage guard is tested with a mocked database size.** The real
  `pg_database_size` query runs only in production.
- **Daily rollups rebuilt by hand** after the November 2026 outage (from hourly
  rollups, so unique-station counts are lower bounds) came from a one-off
  script that is not in the repository or tested.

## How to run

All backend tests, including the PostgreSQL integration tests, run in the
disposable Docker database:

```sh
set -a; . ./.env.example; set +a
docker compose -p radio-atlas-stats -f docker-compose.replay-tests.yml run --build --rm tests \
  /bin/sh -ec 'alembic upgrade head && ruff check . && ruff format --check . && mypy . && pytest -q \
    tests/unit/analytics/aggregation tests/unit/analytics/statistics tests/unit/api/test_statistics.py \
    tests/unit/ingestion/test_retention.py tests/unit/ingestion/test_storage_guard.py \
    tests/integration/analytics/test_aggregation.py tests/integration/analytics/test_aggregation_bind_limit.py \
    tests/integration/analytics/test_statistics.py tests/integration/test_spot_retention.py'
docker compose -p radio-atlas-stats -f docker-compose.replay-tests.yml down --volumes
```

Backend CI runs the same tests on every pull request.

## Exit criteria

- All tests above pass in Docker and in CI.
- Any change to rollup queries, retention or the storage guard adds or updates
  a test in the matching table.
- After a change to retention or ingestion volume, check production disk use
  for several days (see [`Render.md`](../../../docs/deployment/Render.md)).
