# Replay Monitoring

Phase 3 Story 8.2. `GET /health/replay` reports whether replay is working:
how many streams are open, how many sessions are stored and in use, how long
playback frames take, and how often replay operations fail. It returns 503
when replay is unhealthy, so an uptime monitor can alert on it, and the API
logs a warning when health degrades.

The code is in `app/replay/monitoring.py` (counters and thresholds),
`app/api/middleware.py` (request outcomes), `app/api/routes/replay.py`
(streams and frames) and `app/api/routes/health.py` (the endpoint).

## What is measured

| Measure | Source | Survives a restart |
| --- | --- | --- |
| `open_streams` | WebSockets currently open in the API process | No |
| `sessions` | `replay_sessions` in PostgreSQL: count by state, and `active` (updated in the last 5 minutes) | Yes |
| `frames` | Every frame sent: count, reports carried, latency p50, p95 and max | No |
| `errors` | Replay REST requests and streams, by outcome | No |

Frames and errors cover a sliding 15-minute window (`window_seconds`). The
in-process measures reset when the API restarts or redeploys. That's accurate
for the current deployment, which runs one uvicorn process on one instance
(`render.yaml`). With more processes, each would report only its own traffic.

**Active sessions.** A playing session with an open stream is updated every
second, and a session is updated whenever a control request changes it, so
`updated_at` within 5 minutes means someone is using it. `by_state.playing`
alone overstates use: a session left playing when its browser tab closed
stays `playing` until it expires.

**Frame latency** is the time from the start of a stream tick to the frame
being sent: advancing the stored session, fetching the reports in the new
window, serializing and sending them. The stream ticks once a second, so
latency near 1,000 ms means playback can't keep up. Ticks while paused send
nothing and are not measured.

**Errors.**

| Counted as | What |
| --- | --- |
| `requests` | Every request under `/api/v1/replay/` |
| `client_errors` | 4xx responses, plus stream connects to an unknown session (closed with 1008). Normal: expired sessions and rejected seeks. |
| `server_errors` | 5xx responses, including unhandled exceptions |
| `streams_opened` | WebSockets accepted for an existing session |
| `stream_errors` | Streams that ended with an unexpected error. The API logs `Replay stream failed` with the traceback and closes the socket with 1011. |
| `error_rate` | `(server_errors + stream_errors) / (requests + streams_opened)`. Null with no traffic. |

## Health rules

Replay is `unhealthy`, and the endpoint returns 503, when any of these holds:

| Rule | Threshold | Minimum sample |
| --- | --- | --- |
| Error rate | 5% or more | 20 operations in the window |
| Frame latency p95 | 750 ms or more | 20 frames in the window |
| Session counts unreadable | Database query failed | – |

The minimum samples keep one failed request on a quiet day from raising an
alert. `reasons` lists each rule that failed. With no replay traffic the
status is `healthy`. The thresholds are constants in `app/replay/monitoring.py`.

## Alerts

When health changes, the API logs one line:

| Event | Level | When |
| --- | --- | --- |
| `replay_health_degraded` | WARNING | Status became unhealthy. Message: `Replay health degraded: <reasons>` |
| `replay_health_recovered` | INFO | Status became healthy again |

Both carry `reasons`, `open_streams`, `error_rate`, `server_errors`,
`stream_errors`, `frame_latency_p95_ms` and `window_seconds`. Health is
checked whenever `/health/replay` is called and, at most every 30 seconds,
whenever replay traffic is recorded, so the warning appears even if nothing
polls the endpoint. The database rule is checked only by the endpoint.

To be notified rather than search the logs, point an external uptime monitor
at `https://<api host>/health/replay` and alert on non-200 responses. Render's
own health check uses `/health`, so a replay problem never restarts the API.

## Response

Captured from the API in a test container after one session was created,
played for three frames, paused, and an unknown session requested:

```json
{
  "status": "healthy",
  "reasons": [],
  "checked_at": "2026-12-03T22:41:19.377853Z",
  "window_seconds": 900,
  "open_streams": 0,
  "sessions": {
    "total": 1,
    "by_state": { "paused": 1, "playing": 0, "completed": 0 },
    "active": 1,
    "active_window_seconds": 300
  },
  "frames": {
    "count": 3,
    "observations": 0,
    "latency_p50_ms": 10.0,
    "latency_p95_ms": 10.4,
    "latency_max_ms": 10.4
  },
  "errors": {
    "requests": 5,
    "streams_opened": 1,
    "client_errors": 1,
    "server_errors": 0,
    "stream_errors": 0,
    "error_rate": 0.0
  }
}
```

After 20 more requests failed with 500, the endpoint returned `503` with:

```json
{
  "status": "unhealthy",
  "reasons": ["error rate 76.9% over 26 operations (threshold 5%)"],
  "errors": {
    "requests": 25,
    "streams_opened": 1,
    "client_errors": 1,
    "server_errors": 20,
    "stream_errors": 0,
    "error_rate": 0.7692
  }
}
```

(The rest of the body is the same as above.) `sessions` is null when the
database could not be read.
