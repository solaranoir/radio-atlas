# Analytics and Replay Sequence Diagrams

## Purpose

This document describes the Phase 3 runtime flows: replay sessions, the
aggregation pipeline that turns raw spots into rollups, anomaly detection on
those rollups, and the timeline scrubbing interaction that ties replay to the
globe.

The globe's own flows (rendering, selection, filters) are in
[`Sequence_Diagrams.md`](./Sequence_Diagrams.md). Deployment, retention
settings and the storage runbook are in
[`../deployment/Render.md`](../deployment/Render.md).

Names in the diagrams are the real modules and functions, so each step can be
traced in the code:

| Participant | Code |
|---|---|
| Timeline UI | `frontend/src/timeline/TimelineScrubber.tsx`, `useTimeline.ts` |
| Replay store | `frontend/src/replay/replayStore.ts` (what the globe draws during replay) |
| Replay API | `backend/app/api/routes/replay.py` |
| Session service | `backend/app/replay/session/service.py`, `models.py` |
| Stream coordinator | `backend/app/replay/streaming/coordinator.py`, `prefetch.py`, `tick.py` |
| Worker | `backend/app/ingestion/worker.py` (ingestion, aggregation and retention in one process) |
| Aggregation jobs | `backend/app/analytics/aggregation/runtime.py`, `jobs.py` |
| Retention | `backend/app/ingestion/retention.py` |
| Anomaly detection | `backend/app/analytics/anomalies/runtime.py`, `detection.py`, `service.py`, `persistence.py` |

## Replay Session Lifecycle

A replay session is a row in `replay_sessions` holding a time window, a
position, a state and a speed. The REST endpoints change it; the WebSocket
stream advances it while it plays. Every change is committed immediately, so
any API instance can serve the next request.

### Session states

```mermaid
stateDiagram-v2
    [*] --> paused: POST /replay/sessions (position = start_time, speed 1)
    paused --> playing: play
    playing --> paused: pause
    playing --> completed: advance reaches end_time
    paused --> completed: seek to end_time
    playing --> completed: seek to end_time
    completed --> paused: seek before end_time
    playing --> playing: seek before end_time, speed
    paused --> paused: seek, speed
    completed --> completed: play (ignored), pause (ignored), speed
```

`play` is ignored once completed: the client must seek back first. A seek
keeps a playing session playing.

### Control requests

```mermaid
sequenceDiagram
    participant UI as Timeline UI
    participant API as Replay API
    participant Service as ReplaySessionService
    participant Model as ReplaySession
    participant DB as PostgreSQL

    UI->>API: POST /api/v1/replay/sessions {start_time, end_time}
    API->>Service: create_session(now)
    Service->>Model: ReplaySession.create()
    Note right of Model: position = start_time<br/>state = paused, speed = 1
    Service->>DB: Upsert replay_sessions row, commit
    API-->>UI: 201 session

    UI->>API: PATCH /sessions/{id} {action: "seek", position}
    API->>Service: seek_session()
    Service->>DB: Load session
    Service->>Model: seek(position)
    Service->>DB: Upsert, commit
    API-->>UI: 200 session

    UI->>API: PATCH /sessions/{id} {action: "play" | "pause" | "speed"}
    API->>Service: play_session() / pause_session() / set_session_speed()
    Service->>DB: Load, update, upsert, commit
    API-->>UI: 200 session

    alt Session id unknown (expired or never created)
        API-->>UI: 404 Replay session not found
        UI->>API: POST /sessions (recreate), then repeat the seek
    else Empty window, seek outside it, or speed <= 0
        API-->>UI: 422 invalid_replay_request (session unchanged)
    end
```

The client creates a session for the whole timeline history and seeks within
it. It recreates the session when a seek falls outside the session's window or
the server answers 404.

### Streaming playback

Each open WebSocket runs its own one-second loop. A tick advances the stored
session by `elapsed x speed` of historical time and sends the reports observed
in the window it just covered.

```mermaid
sequenceDiagram
    participant UI as Timeline UI
    participant WS as Stream endpoint
    participant Tick as run_replay_stream_tick
    participant Service as ReplaySessionService
    participant Coordinator as ReplayStreamCoordinator
    participant Prefetcher as ReplayObservationPrefetcher
    participant DB as PostgreSQL

    UI->>WS: Connect /sessions/{id}/stream
    WS->>Service: get_session(id)
    alt Session not found
        WS-->>UI: Close 1008
        Note over UI: "Replay expired. Choose a time to reconnect."
    else Session found
        WS-->>UI: {type: "session", state, position}
        loop Every 1 second
            WS->>Tick: run_replay_stream_tick(elapsed = 1 s, expected_position)
            Tick->>Service: get_session(id)
            opt Position differs from expected (a seek happened)
                Tick->>Coordinator: handle_seek()
                Coordinator->>Prefetcher: clear()
            end
            alt State is not playing
                Tick-->>WS: None (nothing sent)
            else Playing
                Tick->>Service: advance_session(elapsed)
                Service->>DB: position += elapsed x speed, commit
                Note right of Service: Reaching end_time sets completed
                Tick->>Coordinator: fetch_window(old position, new position)
                loop Until no next cursor
                    Coordinator->>Prefetcher: fetch_next(window, cursor)
                    Prefetcher->>DB: Page of 100 spots (or use the buffered page)
                    Prefetcher->>DB: Prefetch the following page into the buffer
                end
                Tick-->>WS: position, state, observations
                WS-->>UI: {type: "observations", position, state, observations}
            end
        end
    end

    UI->>WS: Close (Return to live, new session or unmount)
    WS->>WS: WebSocketDisconnect ends the loop
```

Notes:

- The stream advances the session, not a server-wide clock. Two sockets on
  one session would advance it twice per second; the frontend opens one
  socket per session.
- Frames carry no sequence number. The client discards frames whose position
  is outside the session window and frames that arrive while a seek is
  pending (see [Timeline Scrubbing](#timeline-scrubbing)).
- Seek and speed responses come from the REST call, not the stream; the next
  tick starts from the stored position.

### Session expiry

The worker runs `run_replay_cleanup_runtime` at startup and then hourly. It
deletes sessions not updated within `RADIO_ATLAS_REPLAY_SESSION_TTL_SECONDS`
(default 24 hours). A playing session is never idle, because every stream tick
updates it. A client holding a deleted session gets 404 on control requests
and a 1008 close on the stream, and recovers by creating a new session.

```mermaid
sequenceDiagram
    participant Worker
    participant Cleanup as run_replay_cleanup_job
    participant DB as PostgreSQL

    loop At startup, then every hour
        Worker->>Cleanup: run in a thread
        Cleanup->>DB: DELETE replay_sessions WHERE updated_at < now - TTL
        Cleanup->>DB: Commit (on failure: rollback, log, retry next hour)
    end
```

## Aggregation Pipeline

The Render worker runs independent loops in one process (ingestion, aggregation, retention and replay session cleanup). Raw spots
arrive continuously; rollups are rebuilt from raw spots on a schedule; expired
days are rolled up once more and then deleted. Blocking SQL runs in threads
(`asyncio.to_thread`) so it never stalls MQTT intake.

```mermaid
sequenceDiagram
    participant MQTT as PSK Reporter MQTT
    participant Ingest as run_psk_reporter_ingestion
    participant Guard as SpotStorageGuard
    participant Scheduler as run_aggregation_schedules
    participant Jobs as Aggregation jobs
    participant Anomalies as Anomaly runtime
    participant DB as PostgreSQL

    par Ingestion (continuous)
        loop Each spot
            MQTT-->>Ingest: Spot
            Ingest->>Ingest: Normalize, drop recent duplicates
            opt Batch of 100 or 1 s elapsed
                Ingest->>Guard: allows_writes()
                Guard->>DB: pg_database_size (at most once a minute)
                alt Under the storage limit
                    Ingest->>DB: Insert batch into spots, commit
                else At or over the limit
                    Ingest->>Ingest: Drop batch, log once
                end
            end
        end
    and Hourly job (at start, then every hour)
        Scheduler->>Jobs: run_hourly_job
        Jobs->>DB: run_hourly_incremental_refresh: last 2 completed hours
        Note right of DB: Per hour: aggregate spots by band+mode and<br/>by station (sender, receiver), upsert<br/>analytics_band_hourly / analytics_station_hourly
        Jobs->>DB: Commit (on failure: rollback, log, retry next hour)
        opt Anomalies enabled
            Jobs->>Anomalies: run_anomaly_scoring("hour")
        end
    and Daily job (at start, then every 24 hours)
        Scheduler->>Jobs: run_daily_job
        loop Each of the last 2 completed days
            Jobs->>DB: lock_rollup_day (advisory lock)
            alt Day already in spot_retention_days
                Jobs->>Jobs: Skip (raw spots may be partly deleted)
            else
                Jobs->>DB: Aggregate the day, upsert daily rollups
            end
        end
        Jobs->>DB: Commit
        opt Anomalies enabled
            Jobs->>Anomalies: run_anomaly_scoring("day")
        end
        opt Baselines enabled
            Jobs->>Anomalies: run_baseline_refresh()
        end
    end
```

Rollups are idempotent upserts keyed by bucket and dimension, so rerunning a
window replaces it. The hourly lookback re-covers the previous hour, which
picks up spots that arrived late.

### Retention

Retention starts 5 minutes after the worker and runs hourly. It keeps
`RADIO_ATLAS_SPOT_RETENTION_DAYS` full UTC days plus the current day.

```mermaid
sequenceDiagram
    participant Runtime as run_retention_runtime
    participant Retention as run_spot_retention
    participant Jobs as Aggregation jobs
    participant DB as PostgreSQL

    Runtime->>Retention: run_retention_job (every hour)
    Retention->>DB: Oldest spot time
    loop While the oldest day is before the cutoff
        Retention->>DB: Is the day in spot_retention_days?
        alt Not yet marked
            Retention->>DB: Which hours of the day have hourly rollups?
            loop Each hour without a rollup
                Retention->>Jobs: run_hourly_aggregation(hour)
                Jobs->>DB: Upsert hourly rollups
                Retention->>DB: Commit (one hour at a time)
            end
            Retention->>DB: lock_rollup_day, recheck the marker
            Retention->>Jobs: run_daily_aggregation(day)
            Jobs->>DB: Upsert daily rollups
            Retention->>DB: Insert spot_retention_days(day)
            Retention->>DB: Commit (daily rollup and marker together)
        end
        loop 10,000 spots at a time
            Retention->>DB: Delete the day's spots, commit
        end
        Retention->>DB: Next day that has spots
    end
    Retention-->>Runtime: days processed, spots deleted (logged)
```

Marking a day before deleting its spots is what makes deletion safe to
interrupt: a marked day is never re-aggregated, so a restart part way through
deletion cannot overwrite the rollups with lower counts. Committing each hour
means a restart loses at most one hour of rollup work.

### Reading rollups

```mermaid
sequenceDiagram
    participant UI as Frontend
    participant API as API routes
    participant DB as PostgreSQL

    UI->>API: GET /api/v1/statistics/bands | stations | solar-correlation
    API->>DB: Hourly or daily rollups (and solar readings for the correlation)
    API-->>UI: Buckets with counts and SNR

    UI->>API: GET /api/v1/timeline?start_time&end_time
    API->>API: plan_buckets: minute, hour or day for at most 512 buckets
    alt Minute buckets
        API->>DB: Count raw spots
    else Hour or day buckets
        API->>DB: Sum whole rollup buckets
        API->>DB: Count raw spots in partial edge buckets
    end
    API-->>UI: Buckets, busy periods, history bounds
```

## Anomaly Detection Pipeline

Detection compares each rollup bucket with a stored baseline for the same
dimension (band+mode or station) and time slot. Baselines are rebuilt daily;
scoring runs after every hourly and daily aggregation.

```mermaid
sequenceDiagram
    participant Jobs as Aggregation jobs
    participant Baselines as refresh_baselines
    participant Scoring as refresh_anomalies
    participant DB as PostgreSQL
    participant API as Anomalies API
    participant UI as Frontend

    Note over Jobs: Daily job, after the daily rollups
    Jobs->>Scoring: run_anomaly_scoring("day"): yesterday
    Jobs->>Baselines: run_baseline_refresh(as_of = start of today)
    Baselines->>DB: Active buckets and band/station rollups over the lookback
    Baselines->>Baselines: compute_snapshots per dimension and slot
    Baselines->>DB: replace_baselines(version), prune other versions, commit

    Note over Jobs: Hourly job, after the hourly rollups
    Jobs->>Scoring: run_anomaly_scoring("hour"): last 3 completed hours
    Scoring->>DB: load_active_buckets(window)
    Scoring->>DB: Stored baselines for those days
    Scoring->>DB: Band and station rollups, Kp readings for the window
    loop Each active bucket with baselines
        Scoring->>Scoring: score_dimension for every dimension in the slot
        Note right of Scoring: Evidence per metric, composite score,<br/>severity, solar context, ingestion ratio
    end
    loop Each bucket in the window
        Scoring->>Scoring: score_solar (Kp storm level)
    end
    Scoring->>Scoring: Keep candidates at or above the persist severity
    Scoring->>DB: replace_anomalies: delete solar events in the window
    Scoring->>DB: Delete radio events only in buckets that were scored
    Scoring->>DB: Insert kept candidates, commit
    Note over Scoring,DB: On failure: rollback, log, rescore next run

    UI->>API: GET /api/v1/anomalies?start_time&end_time&limit=500
    API->>DB: Events overlapping the range
    API-->>UI: Events with severity, evidence and explanation
    UI->>UI: Timeline lane markers, globe station markers, popovers
```

Rescoring replaces events instead of adding to them, so late spots can remove
an event as well as create one. Buckets scored without baselines keep their
earlier events: only buckets actually scored are cleared. Daily scoring runs
before the baseline refresh, so a day is never part of its own baseline.

## Timeline Scrubbing

Scrubbing moves the cursor immediately and coalesces the server work. The
selected position is local state; the replay session follows it through a
debounced, serialized seek queue; the globe follows the session.

```mermaid
sequenceDiagram
    actor User
    participant UI as TimelineScrubber
    participant Hook as useTimeline
    participant API as Replay API
    participant Obs as Observations API
    participant Store as Replay store
    participant Globe as Globe
    participant WS as Replay stream

    User->>UI: Drag slider, arrow keys, Beginning/End, busy period or anomaly
    UI->>Hook: seek(position)
    Hook->>Hook: Ignore positions outside history
    Hook->>UI: Cursor, slider and time update at once
    Hook->>Hook: queued = latest position, restart 150 ms timer
    Note over Hook: Further moves within 150 ms only replace queued

    Hook->>Hook: Timer fires: drain (waits while a play/pause request is in flight)
    loop While a position is queued
        Hook->>Hook: Take the latest queued position
        opt No session, or position outside its window
            Hook->>API: POST /replay/sessions (whole history)
            API-->>Hook: Session
        end
        Hook->>API: PATCH seek(position)
        alt 404
            Hook->>API: POST /replay/sessions, then PATCH seek again
        end
        API-->>Hook: Session at the new position
        Hook->>UI: Replay time set (Play waits for the stream to connect)
        Hook->>Store: enter(position): globe switches to replay
        Hook->>Obs: GET /observations?start_time=position - window&end_time=position
        Note right of Obs: Window: 15 minutes, or 2 s x speed if longer
        Obs-->>Hook: Reports before the replay time
        Hook->>Store: applyFrame(reports)
        Store-->>Globe: Draw reports, time filter counts back from the replay time
    end

    opt New session id
        Hook->>WS: Open stream (reconnects with backoff 1 s to 15 s)
    end

    User->>UI: Play
    UI->>Hook: control("play")
    Hook->>API: PATCH play
    API-->>Hook: playing
    loop Each stream frame
        WS-->>Hook: {position, state, observations}
        alt A seek is pending or the position is outside the session
            Hook->>Hook: Discard the frame
        else
            Hook->>Store: applyFrame: merge, drop reports older than the window
            Store-->>Globe: Redraw
            Hook->>UI: Move cursor and slider to the frame position
        end
    end

    User->>UI: Return to live
    UI->>Hook: goLive()
    Hook->>WS: Close
    Hook->>Store: exitToLive(): globe shows live reports again
```

Zooming (Show less time, Show more time, All history) refetches
`GET /api/v1/timeline` for the new range but never seeks: the replay position
is independent of the visible range. Anomaly markers for the visible range
come from `GET /api/v1/anomalies`; during replay the globe asks for events
active in the replay hour, so its query changes only once per hour of
playback.

## Related Documentation

- [`Sequence_Diagrams.md`](./Sequence_Diagrams.md): globe runtime flows
- [`Component_Diagrams.md`](./Component_Diagrams.md): component structure
- [`../deployment/Render.md`](../deployment/Render.md): worker, retention and storage
