# Job Logging

Phase 3 Story 8.1. Every scheduled job in the ingestion worker logs its start
and its outcome as one JSON line each, with the same fields, so a run can be
followed and a run of failures noticed from the Render logs alone.

The worker logs JSON to stdout (`app/logging/logger.py`). Each job runs inside
`job_run` (`app/logging/jobs.py`).

## Jobs

| `job` | `operation` | Schedule | What it does |
| --- | --- | --- | --- |
| `aggregation.hourly` | `aggregation` | Hourly | Rolls up the last two completed hours from raw spots |
| `aggregation.daily` | `aggregation` | Daily | Rolls up the last two completed days, skipping days retention has rolled up. A run over 90 minutes completes at WARNING (`slow-run threshold`); see issue #128. |
| `aggregation.station_tops_backfill` | `aggregation` | Hourly, after `aggregation.hourly`, only while buckets lack a station leaderboard | Builds up to 7 daily and 48 hourly leaderboards, newest first |
| `anomalies.scoring.hour` | `anomalies` | Hourly, after aggregation, when `RADIO_ATLAS_ANOMALIES_ENABLED` | Scores the last three hours |
| `anomalies.scoring.day` | `anomalies` | Daily, after aggregation, when enabled | Scores yesterday |
| `anomalies.baselines` | `anomalies` | Daily, after scoring, when `RADIO_ATLAS_BASELINES_ENABLED` | Rebuilds baselines as of today |
| `retention` | `retention` | Hourly, after a startup delay | Rolls up and deletes raw spots older than `RADIO_ATLAS_SPOT_RETENTION_DAYS` |
| `replay.cleanup` | `replay_cleanup` | At startup, then hourly | Deletes idle replay sessions |

## Events

Every run logs `job_started`, then exactly one of `job_completed` or
`job_failed`. All three carry `operation`, `job` and `run_id` (12 hex
characters, shared by the lines of one run), plus any job-specific context
such as `retention_days` or a scoring window.

| `event` | Level | Fields |
| --- | --- | --- |
| `job_started` | INFO | Context only |
| `job_completed` | INFO, or WARNING when the job reported a warning | `duration_ms`, the job's counts (below), `warnings` if any, `recovered_after_failures` if earlier runs failed |
| `job_failed` | ERROR | `duration_ms`, counts recorded before the failure, `error_type`, `error` (first 500 characters), `consecutive_failures`, `retry` (`next_schedule`), `retry_in_seconds`, `exception` (traceback) |

Example lines from the worker running against a test database: a
successful hourly aggregation, then a failure and the recovery after it.

```json
{"timestamp": "2026-12-03T22:17:37.801807+00:00", "level": "INFO", "logger": "app.analytics.aggregation.runtime", "message": "Job aggregation.hourly completed", "event": "job_completed", "operation": "aggregation", "job": "aggregation.hourly", "run_id": "01f1666f140d", "buckets": 2, "band_rows": 0, "station_rows": 0, "spots_aggregated": 0, "days_skipped": 0, "duration_ms": 30}
{"timestamp": "2026-12-03T22:17:37.804854+00:00", "level": "ERROR", "logger": "app.analytics.aggregation.runtime", "message": "Job aggregation.hourly failed; will retry on next schedule", "event": "job_failed", "operation": "aggregation", "job": "aggregation.hourly", "run_id": "2a73996ebf05", "duration_ms": 0, "error_type": "RuntimeError", "error": "connection to server was lost", "consecutive_failures": 1, "retry": "next_schedule", "retry_in_seconds": 3600, "exception": "Traceback (most recent call last): ..."}
{"timestamp": "2026-12-03T22:17:37.811681+00:00", "level": "INFO", "logger": "app.analytics.aggregation.runtime", "message": "Job aggregation.hourly completed", "event": "job_completed", "operation": "aggregation", "job": "aggregation.hourly", "run_id": "385b145033b8", "buckets": 2, "band_rows": 0, "station_rows": 0, "spots_aggregated": 0, "days_skipped": 0, "duration_ms": 5, "recovered_after_failures": 1}
```

## Counts per job

| Job | Fields on completion |
| --- | --- |
| `aggregation.*` | `buckets` (hours or days rolled up), `band_rows`, `station_rows` (rollup rows written), `spots_aggregated` (spots counted into band rollups; spots without a band are excluded), `days_skipped` (daily only: days already rolled up by retention) |
| `aggregation.station_tops_backfill` | `daily_buckets`, `hourly_buckets` (leaderboards built) |
| `anomalies.scoring.*` | `scored_buckets`, `candidates`, `persisted`, `replaced`; context `detector_version`, `resolution`, `start`, `end`. Completes with a warning when some buckets had no stored baselines. |
| `anomalies.baselines` | `baseline_version`, `snapshots`, `band_dimensions`, `station_dimensions`, `pruned_rows`, `quality_*`; context `as_of` |
| `retention` | `cutoff`, `days_processed`, `record_count` (spots deleted); context `retention_days`. Each day processed also logs `Spot retention day processed`. |
| `replay.cleanup` | `record_count` (sessions deleted); context `ttl_seconds` |

## Errors and retries

Jobs are not retried within a run. Each job is idempotent and its next
scheduled run covers the same window again (aggregation and scoring look back
over recent hours; retention resumes from the oldest remaining day), so a
failed run is retried by the next one, `retry_in_seconds` later. A failure
rolls back the run's uncommitted work and never stops the worker, so
ingestion keeps running.

`consecutive_failures` counts failed runs of the same job in a row since the
worker started; the next success logs it as `recovered_after_failures` and
resets it. The count is per process, so a worker restart resets it.

## Searching the logs

Render's log search matches text, so search for the field as it appears in
the JSON:

| To find | Search for |
| --- | --- |
| Any failed job | `"event": "job_failed"` |
| A job failing repeatedly | `"consecutive_failures": 3` (or higher) |
| A recovery | `recovered_after_failures` |
| One job's runs | `"job": "aggregation.hourly"` |
| Every line of one run | its `run_id` |
| Slow runs | `"job": "aggregation.hourly"`, then read `duration_ms` |

As a guide, one busy hour took 139–569 s to roll up on the production
database in November 2026 ([`Statistics_Test_Plan.md`](../testing/Statistics_Test_Plan.md#gaps)).
A run approaching the one-hour schedule interval means aggregation is falling
behind.
