# Load Test Baselines

Phase 3 Story 8.3. Measures aggregation, the statistics API and replay on one
production-sized day of data, with the database and API held to Render's plan
limits. Raw results are in [`../../benchmarks/results/`](../../benchmarks/results/);
the harness is in [`../../benchmarks/`](../../benchmarks/).

**Summary.** At Render's current plan limits, the platform does **not** yet
perform acceptably under a production day's volume:

- **Hourly aggregation and retention keep up.** The hourly job at peak takes
  about 15 minutes against a 60-minute schedule.
- **The daily rollup takes about 1.7 hours**, just inside the 2-hour target.
- **One peak-hour rollup got the database killed for memory** (1 of 2 attempts).
- **The station leaderboard takes 7–75 s per request.** Ten concurrent
  dashboards got the database killed for memory. *Fixed by #124 and #125:
  0.1–0.3 s per request, and 10 users with no errors.*
- **Replay at 60× during the busiest hour** (*fixed by #126: 10 sessions at
  60× now get a frame every 1.0–1.4 s*) delivers a frame every 6 s with
  one viewer and drops the connection with five.
- **Replay at 1× and the band and solar statistics** are fine.

The fixes are in the code, not the plan size (the database plan stays at its
current limits); see [Recommendations](#recommendations).

## Setup

Everything ran locally in Docker (`docker-compose.loadtest.yml`). Nothing
touched Render.

| Service | Limits | Render plan |
| --- | --- | --- |
| PostgreSQL 18 | 0.1 CPU, 256 MB, `shared_buffers=64MB` | radio-atlas-db 0.1c-256mb |
| API | 0.5 CPU, 512 MB, one uvicorn process | radio-atlas-api 0.5c-512mb |

**Data** (`benchmarks/seed.py`, 4.1 GB database):

| Table | Rows | Size | Contents |
| --- | ---: | ---: | --- |
| `spots` | 12,700,016 | 2.8 GB | 29 Nov 2026, one production day. Hourly volume follows a daily curve, from 106k at 02:00 UTC to 952k at 14:00. |
| `analytics_station_hourly` | 4,021,783 | 1.1 GB | The seeded day's real rollups, copied back 6 more days |
| `analytics_station_daily` | 720,000 | 190 MB | Copied back 29 more days |
| `analytics_band_hourly` / `_daily` | 10,800 / 450 | – | 30 days, observation counts jittered ±25% |
| `solar_conditions` | 43,230 | 10 MB | Kp every minute and solar flux daily, 30 days |

The spot mix follows production:

- **Bands:** 20m 55%, 15m 15%, 17m 12%, 10m 12%, 12m 6%.
- **Modes:** FT8 80%, FT4 15%, CW 5%.
- **SNR:** 10% of spots have none.
- **Callsigns:** drawn from skewed pools of 20,000 senders and 4,000 receivers
  (skimmers), so about 24,000 stations are active in each hour.

The seed loads at 2 CPU and 2 GB, which took 9.5 minutes. The database is then
restarted at the plan limits before anything is measured.

## Results

### Aggregation and retention

`benchmarks/aggregation_load.py`, run directly against the database.

| Operation | Spots | Time | Target |
| --- | ---: | ---: | --- |
| Hourly rollup, quiet hour (02:00) | 105,834 | 269 s | – |
| Hourly rollup, typical hour (08:00) | 529,186 | 577 s | – |
| Hourly rollup, peak hour (14:00) | 952,467 | 430 s; **1st attempt: database killed for memory** | – |
| Hourly job at peak (re-aggregates the 2 busiest hours) | 1.89M | ≈ 15 min (2 × 430 s) | ≤ 22 min ✅ (with the memory risk ❌) |
| Full-day hourly backfill (estimate) | 12.7M | ≈ 2.8 h (24 × the 425 s sample mean) | – |
| Daily rollup | 11,747,532 (the peak hour already deleted) | 93 min; ≈ 101 min scaled to 12.7M | ≤ 2 h ✅ (narrowly) |
| Retention delete of the peak hour (10,000-row batches) | 952,467 | 112 s (8,500 spots/s) | – |
| Retention delete of a whole day (extrapolated) | 12.7M | ≈ 25 min | ≤ 60 min ✅ |

Hourly times barely track volume: about 24,000 stations are active even in
the quiet hour, and the station rollup costs as much as the spots scan. The
same 24 hourly rollups took about 9 s per hour while seeding at 2 CPU, so
aggregation is CPU-bound and 0.1 CPU makes it roughly 30–60× slower. The
production busy-hour rollups after the November outage took 139–569 s, which
is consistent with these numbers.

**Peak-hour memory kill.** On the first attempt, the kernel killed the
Postgres backend (`terminated by signal 9`) while it inserted the peak hour's
station rollups. Postgres then restarted every connection and replayed its
log. Each station upsert is one multi-row `INSERT … ON CONFLICT` of about
6,500 rows (65,535 bind parameters, `persistence.py`), which needs a large
parse and plan tree. The retry succeeded, so 256 MB is near the limit, not
far over it. In production the same failure would fail that hour's job,
which the next run retries, and briefly drop the API's connections.

**Daily rollup.** The daily job re-reads the day's spots in three queries:
bands, then senders, then receivers. Each groups the whole day with distinct
counts. The first attempt hit the harness's 30-minute statement cap inside the
first query. A second run with a 150-minute cap finished in 93 minutes without
running out of memory. That run came after the retention test had deleted the
peak hour, so it covered 11.75M spots; scaled linearly, a full day takes about
101 minutes. The app sets no statement timeout of its own, so production
would not be cut off. A busier day would push past 2 hours, and the job holds
most of the database's 0.1 CPU for that whole time, slowing everything else
that shares it.

### Statistics API

`benchmarks/statistics_load.py`. Each simulated user loads the dashboard in a
loop: bands, the busiest 15 stations and Kp correlation in parallel, cycling
the 24h, 7d and 30d presets. Each level runs for 60 s; the client times out
after 120 s.

| Users | Dashboards loaded | Dashboard p50 / p95 | Errors | Target |
| ---: | ---: | --- | --- | --- |
| 1 | 2 | 7.5 s / 52.6 s | 0 | – |
| 5 | 6 | 67 s / 120 s | 2 client timeouts | p95 ≤ 2 s ❌ |
| 10 | – | – | **Database killed for memory**; 473 of 513 requests failed | – |

By endpoint, for one user:

| Endpoint | 24h | 7d | 30d |
| --- | ---: | ---: | ---: |
| `/statistics/bands` | 0.13 s | 0.98 s | 0.53 s (5 users) |
| `/statistics/solar-correlation` (Kp) | 0.18 s | 1.6 s | 4.8 s (5 users) |
| `/statistics/stations?limit=15` | 7.5 s | 53 s | 46 s (5 users) |

With 5 users, bands and solar on the 24h preset still have a p95 under 1 s.
**The station leaderboard is the bottleneck.** `build_top_stations_query`
groups every station rollup row in the range to find the busiest 15:

- 24h preset: about 576,000 hourly rows.
- 7d preset: about 4 million hourly rows.
- 30d preset: 720,000 daily rows.

At 10 users, the kernel killed a backend running that query on
`analytics_station_daily`. Postgres restarted every connection, so the API
also failed bands, solar and `/health/replay` until it came back.

#### After the leaderboard fix (#124) and memory safety (#125)

Same data, limits and harness. Reseeded on 4 Dec 2026, with the API's 30 s
statement timeout as on Render. Results:
[`statistics-after-124.json`](../../benchmarks/results/statistics-after-124.json).

| Users | Dashboards loaded | Dashboard p50 / p95 | Errors | Target |
| ---: | ---: | --- | --- | --- |
| 1 | 287 | 0.15 s / 0.54 s | 0 | – |
| 5 | 203 | 1.4 s / 2.9 s (all presets) | 0 | p95 ≤ 2 s on 24h ✅ (every 24h endpoint p95 ≤ 1.5 s) |
| 10 | 178 | 2.7 s / 7.8 s | 0 (no memory kills) | – |

| Endpoint, p50 for 1 user | 24h | 7d | 30d |
| --- | ---: | ---: | ---: |
| `/statistics/stations?limit=15` | 0.10 s (was 7.5 s) | 0.30 s (was 53 s) | 0.07 s |
| `/statistics/bands` | 0.06 s | 0.25 s | 0.06 s |
| `/statistics/solar-correlation` | 0.08 s | 0.23 s | 0.13 s |

The leaderboard is no longer the bottleneck. With 5 or more users, all three
endpoints slow together as they share the database's 0.1 CPU. The 5-user
dashboard p95 across all presets (2.9 s) is driven by the 7d and 30d presets.

### Replay

`benchmarks/replay_load.py`. Each session covers the seeded day, seeks to
14:00 (952k spots in the hour), plays and reads frames for 30 s. The stream
ticks every second, so a healthy session gets a frame about every 1 s.

| Speed × sessions | Frames | Frame interval p50 / p95 | Reports per frame | Frame size | Result | Target |
| --- | ---: | --- | ---: | ---: | --- | --- |
| 60× × 1 | 5 | 6.2 s / 6.5 s | 15,900 | 6.2 MB | Too slow | – |
| 60× × 5 | 1 each | – | 16,000 | 6.2 MB | All 5 dropped: keepalive ping timeout | p95 ≤ 1.5 s, no errors ❌ |
| 60× × 10 | 1 each | – | 16,000 | 6.2 MB | All 10 dropped: keepalive ping timeout | – |
| 1× × 10 | 217 | 1.08 s / 2.6 s | 270 | 136 KB | Works, some late frames | – |
| 3600× × 1 | 0 | – | ≈ 950,000 expected | – | Dropped before the first frame | – |

The API process stayed under 512 MB (peak 361 MB). The limit is CPU: building
and serializing a 6 MB JSON frame takes several seconds at 0.5 CPU. That work
runs on the event loop, so other streams' keepalive pings and other requests
wait behind it; `/health/replay` itself timed out after the run.

Replay monitoring worked as designed. The API logged `replay_health_degraded`
(`frame latency p95 8274 ms (threshold 750 ms)`) during the 60× levels.

60× during quiet hours is lighter: at 02:00, about 1,800 reports per frame.
The frontend offers 1×, 60× and 3600× to every user.

#### After the frame cap (#126) and disconnect fix (#127)

Same data, limits and harness, reseeded on 4 Dec 2026. Results:
[`replay-after-126.json`](../../benchmarks/results/replay-after-126.json).

| Speed × sessions | Frames | Frame interval p50 / p95 | Reports per frame | Frame size | Errors | Target |
| --- | ---: | --- | ---: | ---: | --- | --- |
| 60× × 1 | 28 | 1.05 s / 1.22 s | 500 (capped) | 193 KB | 0 | – |
| 60× × 5 | 138 | 1.07 s / 1.26 s | 500 (capped) | 193 KB | 0 | p95 ≤ 1.5 s, no errors ✅ |
| 60× × 10 | 279 | 1.04 s / 1.39 s | 500 (capped) | 193 KB | 0 | – |
| 1× × 10 | 271 | 1.03 s / 1.54 s | 268 | 102 KB | 0 | – |
| 3600× × 1 | 10, then `completed` at the end of the day | 1.03 s / 1.14 s | 500 (capped) | 194 KB | 0 | – |

Each frame is now at most the newest 500 reports in its window, which is what
the globe draws anyway, and the tick's database and serialization work runs
off the event loop. After the run, `/health/replay` reported `healthy`, 0 open
streams and a frame latency p95 of 409 ms. The API peaked under 100 MB and
Postgres was not killed. (The harness first counted the 3600× session's
completion as a missing frame; it now stops at `completed`.)

**Leaked streams (found while building the harness, fixed by #127).** If a client
disconnects while its session is paused or completed, the server never
notices: its stream loop sends nothing and polls the session every second
until the API restarts. The harness avoids triggering this by closing while
playing and pausing afterwards.

## Recommendations

None of these needs more database spend.

1. **Station leaderboard** (#124). Done: per-bucket top-500 tables, written
   by the aggregation jobs. See the "after" results above.
2. **Database memory safety** (#125).
   - Set a per-role `statement_timeout` for the API (for example, 30 s) so one
     slow request can't hold memory.
   - Set `max_parallel_workers_per_gather = 0`, since parallel workers add
     memory and buy nothing on 0.1 CPU.
   - Shrink station upsert chunks to about 1,000 rows.
3. **Replay frames** (#126). Done: at most the newest 500 reports per frame,
   with the tick run off the event loop. See the "after" results above.
4. **Detect closed replay sockets while paused** (#127). Done: a reader task
   ends the stream when the client disconnects.
5. **Daily rollup** (#128). Build the daily rollup from the hourly rollups rather than re-reading every spot: sum the counts and combine the SNR aggregates. That reads about 24 × 24,000 station rows instead of 12.7M spots. Distinct counterparty counts can't be summed across hours, so either drop them from the daily table or accept an upper bound.

## Running the load tests

From the repository root, with `.env.example` loaded (`set -a; . ./.env.example; set +a`):

```sh
export COMPOSE_PROJECT_NAME=ra-load
compose="docker-compose -f docker-compose.loadtest.yml"

# 1. Seed at higher limits (about 10 minutes, 4 GB of Docker disk).
LOADTEST_DB_CPUS=2 LOADTEST_DB_MEMORY=2g $compose up -d db
LOADTEST_DB_CPUS=2 LOADTEST_DB_MEMORY=2g $compose run --rm runner \
  sh -c 'alembic upgrade head && python -m benchmarks.seed'

# 2. Restart at Render's limits and start the API; wait until it is healthy.
$compose up -d --force-recreate db api

# 3. Statistics and replay (restart the API between them).
$compose run --rm runner python -m benchmarks.statistics_load
$compose restart api
$compose run --rm runner python -m benchmarks.replay_load

# 4. Aggregation last: it deletes the peak hour's spots. About 1 hour.
$compose stop api
$compose run --rm runner python -m benchmarks.aggregation_load

# 5. Clean up.
$compose down -v
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `LOADTEST_SPOTS_PER_DAY` | 12,700,000 | Spots seeded for the day |
| `LOADTEST_STATISTICS_USERS` | `1,5,10` | Concurrent users per level |
| `LOADTEST_STATISTICS_SECONDS` | 60 | Seconds per level |
| `LOADTEST_REPLAY_LEVELS` | `60x1,60x5,60x10,1x10,3600x1` | `speed x sessions` per level |
| `LOADTEST_REPLAY_SECONDS` | 30 | Seconds each session reads frames |
| `LOADTEST_AGGREGATION_STEPS` | `quiet,typical,peak,daily,delete` | Steps to run, to resume after a failure |
| `LOADTEST_STATEMENT_TIMEOUT_MINUTES` | 30 | Cap on each aggregation statement |
| `LOADTEST_DB_CPUS`, `LOADTEST_DB_MEMORY` | `0.1`, `256m` | Database limits |

For a quick check of the harness, set `LOADTEST_SPOTS_PER_DAY=240000`; the
seed then takes about a minute. The harness refuses any database other than
`radio_atlas_loadtest`.

## Caveats

- **Synthetic data.** The callsign pools (24,000 active stations per hour)
  drive the station rollup and leaderboard costs. If production has more
  distinct stations, those costs are higher.
- **Docker vs Render.** Docker CPU quotas and memory cgroups approximate
  Render's limits. The memory limit counts the page cache, which the kernel
  reclaims before it kills a process, but Postgres' 64 MB of shared buffers
  can't be reclaimed.
- **Results vary between runs.** Each figure is a single run, and memory
  kills are intermittent, as the two peak-hour attempts showed.
- **Statistics and replay ran on an idle worker.** In production, ingestion
  and aggregation share the database's 0.1 CPU, so real latency would be
  higher.
