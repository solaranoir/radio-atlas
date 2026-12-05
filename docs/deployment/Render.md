# Deploy Radio Atlas on Render

The root render.yaml defines a static frontend, Docker API, ingestion worker and Postgres. The API, worker and database use paid plans in Oregon; review the total price shown by Render before creating resources.

The Blueprint no longer includes the `radio-atlas-cache` Key Value service: nothing used it (#116). Removing a service from the Blueprint does not delete it on Render, so delete an existing `radio-atlas-cache` in the dashboard to stop its charge.

## First deployment

1. Merge Story 4.4 and these deployment changes into main after Docker verification.
2. In Render, select New > Blueprint, authorize GitHub access to solaranoir/radio-atlas, select main, and use render.yaml.
3. Supply VITE_API_BASE_URL as the API's public HTTPS URL (no trailing slash or /api/v1). Supply RADIO_ATLAS_CORS_ORIGINS as a JSON array containing the frontend's exact HTTPS origin, for example ["https://your-frontend.onrender.com"]. If assigned URLs are not known during creation, update both environment values after creation and redeploy frontend and API. Do not assume service names equal assigned hostnames.
4. Review resources and prices, then create the Blueprint. Database/cache connection strings are populated internally; do not copy secrets into source code.
5. Confirm migrations complete before API startup. The startup command binds to Render's PORT; local Compose still runs migrations automatically and defaults to port 8000.
6. Confirm /health responds, both external providers ingest, and aggregation jobs run. Check logs after at least one scheduling interval: every worker job logs `job_completed` or `job_failed` with its counts and duration (see [`Job_Logging.md`](../../backend/docs/architecture/Job_Logging.md)). `GET /health/replay` reports replay health and returns 503 when it is unhealthy; point an external uptime monitor at it to be alerted ([`Replay_Monitoring.md`](../../backend/docs/architecture/Replay_Monitoring.md)). The existing /health endpoint returns 200 even for unhealthy providers: inspect its JSON and logs too.
7. Open the frontend, validate timeline data and seek/play/pause, and check the browser Network panel for a secure WebSocket connection. Verify reconnection after an API redeploy.

A new database contains no local history. Let ingestion accumulate observations or perform a separately planned import and rollup backfill. Never point cloud services at the development database.

## Runtime constraints

The updated Blueprint runs ingestion and aggregation in a dedicated single worker and disables them inside the API. Keep one worker instance until distributed scheduling coordination exists. The worker also deletes replay sessions idle for longer than `RADIO_ATLAS_REPLAY_SESSION_TTL_SECONDS` (default 24 hours) once an hour; a session that is playing stays current because each stream tick updates it. See Ingestion_4_6.md for cutover instructions. Rolling deploys can briefly overlap instances; monitor ingestion and idempotent rollups. Review storage growth as data accumulates.

### Hourly rollups in the worker

The worker counts each committed batch of spots into an in-memory accumulator for its UTC hour and writes that hour's band and station rollups and leaderboard 10 minutes after the hour ends (issue #110). Each written hour gets a row in `analytics_live_hours`, and the hourly refresh skips those hours instead of scanning their raw spots. Integration tests show the worker's rollups match the raw-spot rollup exactly, unique station counts included. Writes are logged as `aggregation.live_hourly`, and the hourly refresh logs `hours_skipped`.

The raw-spot rollup remains the fallback. The worker writes an hour from memory only if it was running when the hour began. The hour a deploy or restart falls in is rolled up from raw spots by the next hourly refresh, at the old cost of a few minutes per busy hour. A write that fails is retried every minute until the worker restarts. Spots that arrive after an hour has been written are counted as late. Up to 0.1% of the hour's spots are left out of its rollups and recorded in `late_spot_count`. More than that removes the hour's `analytics_live_hours` row, so the raw-spot refresh rebuilds it, as long as the hour is still within the refresh's two-hour lookback. Late arrivals are logged as `Late spots for an hour already rolled up from memory`.

The counts take memory on the 512 MB worker. One peak hour (952,467 spots, about 864,000 distinct sender–receiver pairs) took about 80 MB, and about 120 MB with three times as many callsigns. Building the rows to write adds 10–26 MB for a few tenths of a second. Counting costs about 3 µs per spot (`python -m benchmarks.live_rollup_memory`; results in `backend/benchmarks/results/live_rollups.json`). Memory grows with spots per hour, because nearly every spot is a distinct pair, so check worker memory before widening the MQTT topics. `RADIO_ATLAS_LIVE_ROLLUPS_ENABLED=false` turns this off and rolls up every hour from raw spots, as before. Daily rollups are still built from raw spots (issue #128).

### Worker schedule and deploys

The worker's database-heavy jobs run at fixed UTC times, never at startup, and one at a time:

| Job | When |
| --- | --- |
| Hourly rollup refresh | 15 minutes past each hour, after the live write at 10 past |
| Daily rollup refresh (last two completed days) | 02:00 UTC |
| Spot retention | 40 minutes past each hour |

They share one lock. A job that comes due while another runs waits for it, then schedules its next run from when it finished, so late runs are skipped rather than stacked. The hourly refresh looks back two hours and the daily refresh two days, so a skipped or missed run (for example during a deploy at 02:00) is covered by the next. The live write every minute is light and does not take the lock.

Before December 2026 every job also ran when the worker started. Each deploy then began a two-day daily rollup (about 100 minutes of raw-spot scans) alongside the hourly rollup and ingestion. On 2026-12-05 four merges between 14:47 and 15:38 UTC, near the daily peak, were followed at 16:08 by Postgres being killed for memory (`terminated by signal 9`). It recovered in about 10 seconds.

Every restart also costs the in-progress hour its in-memory rollup, so render.yaml limits automatic deploys with `buildFilter`:

- The API redeploys for changes under `backend/` except docs, tests, benchmarks and Markdown.
- The worker also ignores `backend/scripts/` and `backend/app/ai/`. It never imports `app.ai`, and `tests/unit/ingestion/test_worker_imports.py` fails if it starts to. If that test fails, remove `backend/app/ai/**` from the worker's `ignoredPaths`.

Filters apply only to automatic deploys; manual deploys always run. Changes to render.yaml are synced regardless of the filters, and a sync replaces each service's filter settings. Render documents `buildFilter` for all Git-backed services. After the first sync, check that a docs-only merge leaves the worker running. Even with the filters, merges that change worker code are best made outside 13:00–17:00 UTC.

### Database memory

The database plan has 256 MB of memory, and load tests (Story 8.3, `backend/docs/testing/Load_Test_Baselines.md`) got PostgreSQL killed for memory, which resets every connection. Two settings limit that:

- Every connection from the API and the worker turns off parallel query workers (`max_parallel_workers_per_gather=0`). Each worker is another backend process, and on 0.1 CPU it makes nothing faster.
- `RADIO_ATLAS_DB_STATEMENT_TIMEOUT_SECONDS` (application default 0, off; render.yaml sets 30 on the API only) cancels any API query that runs longer. The request returns `503` with code `query_timeout`. Don't set it on the worker: hourly and daily rollups run for minutes to hours.

Rollup upserts send at most 1,000 rows per statement.

The station leaderboard reads per-bucket top-500 tables (`analytics_station_top_hourly` and `_daily`, about 12,000 rows a day) instead of every station rollup. After the deploy that adds them, the worker fills them for existing rollups, newest first, 48 hours and 7 days per hourly run, logged as `aggregation.station_tops_backfill`. Leaderboards for older ranges are empty until their buckets are filled.

## Spot retention and MQTT topics

The worker deletes raw spots older than `RADIO_ATLAS_SPOT_RETENTION_DAYS` (application default 14; render.yaml sets 3; 0 disables; minimum 1). Retention runs at 40 minutes past each hour (see Worker schedule and deploys). Each expired UTC day is processed oldest-first. Each hour of the day that has no hourly rollup yet is rolled up from raw spots and committed on its own. The day's daily rollup is then rebuilt and the day is recorded in `spot_retention_days` in one transaction, and its spots are deleted in 10,000-row committed batches. Hours the hourly refresh already rolled up are not recomputed, so a run on a healthy system does little aggregation work. Rollups are kept indefinitely, so analytics, the timeline and anomaly detection keep their full history. Raw-spot replay covers only the retention window.

The daily incremental refresh, which rebuilds the last two completed days from raw spots, skips days already recorded in `spot_retention_days`, so the retention window can be shorter than its lookback. Both jobs take a per-day advisory lock before deciding whether to aggregate a day, so the refresh never re-aggregates a day whose spots retention is deleting.

Rolling up missing hours before deleting a day repairs hours a failed aggregation run missed. Because each hour commits separately, a restart or dropped connection loses at most one hour of rollup work, and the next run carries on from the hours still missing. Before December 2026 the whole day was one transaction: at about 1 million spots an hour each hourly rollup took 2–3.5 minutes on the 0.1 CPU database, the day never finished, and raw spots piled up until the disk filled. Deleted rows free space for reuse inside Postgres, so the disk stops growing but does not shrink.

Size the retention window and disk together. The job keeps N full UTC days plus the current day, so peak raw storage is about (N + 1) x daily volume. From 20 to 30 November 2026 the five subscribed bands averaged about 12.7 million spots a day (11.5–15.8 million), and 139 million raw spots took 29 GB with all indexes: about 220 bytes per spot, or 2.6 GB a day. With 3 days, raw spots peak at about 10.5 GB. 20m FT8 alone peaked at about 540,000 spots per hour. Measure again with `pg_total_relation_size('spots')` after changing topics.

Thinning raw spots (keeping one spot per sender, receiver, band and mode per time window) was measured and rejected: a 2-, 5- or 10-minute window kept 99–100% of spots in a busy and a quiet hour, because almost every spot is a distinct path.

### Storage guard

`RADIO_ATLAS_SPOT_STORAGE_LIMIT_GB` (application default 0, off; render.yaml sets 30 of the 35 GB disk) checks `pg_database_size` at most once a minute. At or above the limit, the worker drops new spots instead of storing them and logs `Database at storage limit; spot storage paused`. Rollups, retention and NOAA ingestion keep running. Deleted rows do not shrink table files, so the pause usually stays in place until an operator frees space (see below). Search the worker logs for that message as an early warning.

### If the disk fills

Render suspends the database when its disk is full. Keep the worker suspended, resume the database from its Info page, and free space before resuming the worker. Within the current budget, do not raise storage: storage cannot be reduced later. Run all steps from the `radio-atlas-api` Shell, paste scripts as one base64 line rather than a heredoc, and record each step.

1. Free a little room first with a statement that writes almost nothing. `DROP INDEX` on a large `spots` index does this; with no free space, even an `UPDATE` can crash the server. Record the `pg_get_indexdef` output so the index can be recreated.
2. Check rollup coverage per day (`analytics_band_hourly` hours per day). Roll up the missing hours one transaction at a time before deleting raw spots; each busy hour takes minutes, so run the backfill under `nohup` with a log.
3. Build missing daily rollups. Days rebuilt from hourly rollups have exact totals and SNR, but their unique station counts are the largest single-hour count, a lower bound.
4. `TRUNCATE spots` to return its space to the disk at once, then recreate any dropped indexes; on the empty table this is instant.
5. Resume the worker and watch its logs for the storage-guard message and retention completions.

Keep `diskSizeGB` in render.yaml in step with the dashboard value.

`PSK_REPORTER_MQTT_TOPICS` takes a JSON array of topics, for example `["pskr/filter/v2/+/FT8/#","pskr/filter/v2/+/FT4/#"]` for FT8 and FT4 on all bands. The application default remains `["pskr/filter/v2/20m/FT8/#"]`; render.yaml subscribes to FT8, FT4 and CW on 20m, 10m, 12m, 15m and 17m. A 2-minute sample at 03:17 UTC on 2026-11-05 measured about 219 spots/s across all bands and modes, 205/s of them FT8. A 3-minute sample at about 19:36 UTC on 2026-11-08 measured about 470 spots/s for FT8, FT4 and CW on all bands: 20m 119, 40m 111, 80m 62, 10m 39, 15m 35, 17m 27, 30m 25, 12m 22, 60m 15 and 160m 15. Rates vary with time of day, day of week and conditions. Check database CPU, insert latency and MQTT queue warnings before widening the topics on the current plans.

## Known storage and history limitations

The production settings of five bands, 3 retention days and a 35 GB disk follow three database suspensions in November 2026. The second, on 2026-11-19, came from 3 retention days: raw spots reached 26 GB of a 29 GB database at about 6.5 GB per day. Raw spots were cleared again after rolling up every finished day. All-band ingestion filled the 15 GB disk before the 14-day window deleted anything. Raw spots were then cleared once, so raw replay starts when ingestion resumed. A third suspension, on 2026-11-30, came from retention stalling: it had processed no day since 2026-11-19, because rolling up a whole day in one transaction never finished at about 12 million spots a day. Retention was then set to 3 days, with each hour committed separately. Hourly rollups for 20–30 November were backfilled by hand and the daily rollups rebuilt from them, so those days' unique station counts are lower bounds. Aurora grids for every past 5-minute observation also held 3.4 GB; only the latest is now kept.

- **Only five bands are collected.** 40m, 80m, 30m, 60m, 160m and other bands are no longer ingested. Rollups, the timeline, statistics and anomaly baselines cover only the subscribed bands from that point, so all-band totals are not comparable across the change. The daily rollup for the UTC day ingestion resumed may undercount, because it is rebuilt from spots received after the clear.

- **Raw history is short.** Replay and minute-resolution timeline data cover only the retained raw spots: 3 full UTC days plus the current day. Hourly and daily rollups are kept, but they have no geographic or per-spot detail and cannot rebuild replay.
- **Expired replay ranges are not rejected.** Creating a replay session does not check the range against retained data, so a session for an expired range returns no observations and no error. The timeline's history bounds extend back to the earliest rollup, so they can include times that replay cannot show.
- **Zero does not always mean no activity.** Minute-resolution timeline buckets older than the raw window count as zero. Downtime gaps also look like quiet periods.
- **Outages leave permanent gaps.** The worker reads a live MQTT feed and does not backfill, so spots published while it is stopped are not recovered.
- **The storage guard pauses rather than recovers.** Once the database reaches `RADIO_ATLAS_SPOT_STORAGE_LIMIT_GB`, spots are dropped until an operator frees space, so the pause leaves a gap in the data. Raising the ingestion rate or retention days can still trip it.
- **Some rollups still scan raw spots.** Hourly rollups come from the worker's memory, except for the hour around each deploy or restart and hours with too many late spots, which scan their raw spots and take minutes each on the 0.1 CPU database. Daily rollups always scan a full day of raw spots (see issue #128); they run at 02:00 UTC, never on deploy.
- **Capacity figures are estimates.** The ingestion rates come from two short samples, and bytes per spot comes from synthetic data. The current topics run close to the disk budget of about 230 spots/s on average. Check real disk use for several days after changing topics or retention.
- **Rollups grow indefinitely.** Hourly station rollups add one row per callsign, direction and hour and are never deleted. Their long-term size has not been measured, so include them in disk reviews.

Longer raw history or more bands need more storage. Time-partitioning `spots` could make deletion cheaper, but it is not implemented and would not reduce the storage a given window needs.

Historical globe frame integration remains separate Story 6.1 work. Deploying the timeline does not provide it.

## Verification

Run the existing frontend Docker harness. For backend checks, use the disposable database Compose project with an existing environment file containing POSTGRES_USER and POSTGRES_PASSWORD:

```sh
docker compose --env-file backend/.env -p radio-atlas-render-check -f docker-compose.replay-tests.yml run --build --rm tests /bin/sh -ec 'ruff format --check app/config.py app/main.py tests/unit/test_deployment_config.py && ruff check app/config.py app/main.py tests/unit/test_deployment_config.py && mypy && alembic upgrade head && pytest tests/unit/test_deployment_config.py tests/unit/api/test_app.py tests/unit/analytics/aggregation/test_runtime.py tests/unit/ingestion/test_runtime.py'
```

Validate render.yaml in Render's Blueprint preview before creation. No resources have been provisioned from the assistant session; account access and Docker socket access are unavailable.

References: https://render.com/docs/blueprint-spec and https://render.com/docs/deploys.
