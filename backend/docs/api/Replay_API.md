# Replay API

Replay plays stored history back over a WebSocket. A client creates a
session for a historical window, controls it over REST (seek, speed, play,
pause), and receives the reports for each step of playback on a stream.
Sessions are stored in PostgreSQL, so any API instance can serve any session.
The design is in [`Replay_Architecture.md`](../architecture/Replay_Architecture.md)
and the flows are diagrammed in
[`Analytics_Replay_Sequence_Diagrams.md`](../../../docs/architecture/Analytics_Replay_Sequence_Diagrams.md#replay-session-lifecycle).

| Endpoint | Purpose |
| --- | --- |
| `POST /api/v1/replay/sessions` | Create a paused session for a window |
| `GET /api/v1/replay/sessions/{session_id}` | Read a session |
| `PATCH /api/v1/replay/sessions/{session_id}` | Seek, change speed, play or pause |
| `WS /api/v1/replay/sessions/{session_id}/stream` | Receive playback frames |

All timestamps are UTC. Always send a timezone (`Z` or an offset). The API
doesn't reject timestamps without one yet: create accepts them, but a seek
with one returns 500. The examples on this page were captured from the API
running against synthetic data.

## Sessions

A session has a fixed window `[start_time, end_time]`, a `position` inside
it, a `speed` and a `state`:

| State | Meaning |
| --- | --- |
| `paused` | Not advancing. New sessions start paused at `start_time`. |
| `playing` | Advancing by `speed` seconds of history per second of wall time while a stream is open. |
| `completed` | `position` reached `end_time`. Play does nothing; seek back to replay. |

### Create

```sh
curl -X POST "$API/api/v1/replay/sessions" \
  -H 'Content-Type: application/json' \
  -d '{"start_time": "2026-11-29T00:00:00Z", "end_time": "2026-11-29T03:00:00Z"}'
```

`201 Created`:

```json
{
  "session_id": "6871dc8b-df1f-400a-b8d6-d08bbdb88030",
  "start_time": "2026-11-29T00:00:00Z",
  "end_time": "2026-11-29T03:00:00Z",
  "position": "2026-11-29T00:00:00Z",
  "state": "paused",
  "speed": 1.0,
  "created_at": "2026-12-03T20:41:30.805806Z",
  "updated_at": "2026-12-03T20:41:30.805806Z"
}
```

`start_time` must be before `end_time`. The window is not checked against
stored history: a window with no reports plays back empty frames. Raw spots
are kept only for the retention window (`RADIO_ATLAS_SPOT_RETENTION_DAYS`,
three days in production), so older windows replay without reports. The
frontend sets the window from the timeline's `history` range.

### Control

`PATCH` takes one action per request and returns the updated session in the
same shape as above.

| Body | Effect |
| --- | --- |
| `{"action": "seek", "position": "2026-11-29T01:00:00Z"}` | Move to `position`, which must be inside the window (both ends allowed). Keeps `state`, except that seeking to `end_time` completes the session and seeking back from `completed` pauses it. Microsecond precision is kept. |
| `{"action": "speed", "speed": 600}` | Seconds of history per second. Any positive number; the frontend offers 1 (real time), 60 and 3600. |
| `{"action": "play"}` | `paused` to `playing`. No effect on a completed session. |
| `{"action": "pause"}` | `playing` to `paused`. |

Repeating an action that changes nothing (play while playing, pause while
paused) succeeds and leaves `updated_at` unchanged.

```sh
curl -X PATCH "$API/api/v1/replay/sessions/$SESSION" \
  -H 'Content-Type: application/json' -d '{"action": "seek", "position": "2026-11-29T01:00:00Z"}'
```

```json
{
  "session_id": "6871dc8b-df1f-400a-b8d6-d08bbdb88030",
  "start_time": "2026-11-29T00:00:00Z",
  "end_time": "2026-11-29T03:00:00Z",
  "position": "2026-11-29T01:00:00Z",
  "state": "paused",
  "speed": 600.0,
  "created_at": "2026-12-03T20:41:30.805806Z",
  "updated_at": "2026-12-03T20:41:30.816728Z"
}
```

### Expiry

The ingestion worker deletes sessions not updated for
`RADIO_ATLAS_REPLAY_SESSION_TTL_SECONDS` (default 24 hours), checking at
startup and then hourly. A playing session is updated on every stream tick,
so only idle sessions expire. Requests for a deleted session return 404;
clients should create a new session and repeat the request, as the frontend
does.

## Stream

```text
ws://localhost:8000/api/v1/replay/sessions/{session_id}/stream
```

The server sends JSON messages; it ignores anything the client sends.
Control the session with `PATCH`, not over the socket.

On connect, the server sends the session's current state:

```json
{
  "type": "session",
  "session_id": "6871dc8b-df1f-400a-b8d6-d08bbdb88030",
  "state": "playing",
  "position": "2026-11-29T01:00:00+00:00"
}
```

Every second while the session is `playing`, the server advances the stored
session by `speed` seconds and sends the reports observed in the half-open
window `[previous position, new position)`, oldest first: at most the newest
500 of them. At speed 600 each
frame covers 10 minutes. This example frame is from a test run with a shorter
tick, so it covers 2 minutes:

```json
{
  "type": "observations",
  "session_id": "6871dc8b-df1f-400a-b8d6-d08bbdb88030",
  "position": "2026-11-29T01:02:00+00:00",
  "state": "playing",
  "observations": [
    {
      "id": 25,
      "provider_id": 1,
      "sequence_number": 25,
      "sender_station_id": null,
      "receiver_station_id": null,
      "sender_callsign": "DL2XYZ",
      "receiver_callsign": "W6GHI",
      "sender_grid": "JO62",
      "receiver_grid": "CM87",
      "frequency_hz": 7074000,
      "band": "40m",
      "mode": "FT8",
      "snr_db": -20,
      "observed_at": "2026-11-29T01:00:00Z",
      "transmitted_at": null,
      "sender_entity_id": null,
      "receiver_entity_id": null
    }
  ],
  "truncated": false
}
```

Observations have the same fields as `GET /api/v1/observations`. A frame
carries at most the 500 newest reports in its window. `truncated` is `true`
when the window held more: at 60× in a busy hour a window holds about 16,000
reports. The globe draws only the newest 500 buffered reports anyway
(`REPLAY_BUFFER_LIMIT` in the frontend), so it shows the same thing either
way. For complete history over a range, use `GET /api/v1/observations` or the
statistics endpoints. The frame that reaches `end_time` has `state: "completed"`, and
no frames follow it.

Things clients should know:

- **No frames while paused.** Seek and speed changes are confirmed by the
  `PATCH` response, not by a frame. After a seek, the next frame starts from
  the new position.
- **Stream timestamps use `+00:00`**, REST responses use `Z`. Both are
  ISO 8601 UTC; parse them, don't compare them as strings.
- **One socket per session.** Each open socket advances the session, so two
  sockets on one session play it at twice the speed.
- **Closing.** An unknown session id is accepted and then closed with code
  1008. The server notices a client disconnect within a second, including
  while the session is paused. An unexpected server error closes the socket with 1011. If the session expires while a socket is open, the socket stays open
  but sends nothing more. Reconnect, or create a new session, after a 404 on
  any control request.

## Errors

| Status | Body | When |
| --- | --- | --- |
| 404 | `{"detail": "Replay session not found"}` | Unknown or expired session |
| 400 | `{"detail": "Position is required for seek"}` | `seek` without `position` |
| 400 | `{"detail": "Speed is required for speed change"}` | `speed` without `speed` |
| 400 | `{"detail": "Unsupported replay action"}` | Any other `action` |
| 422 | `{"error": {"code": "invalid_replay_request", "message": "position must be within replay window"}}` | Seek outside the window |
| 422 | `{"error": {"code": "invalid_replay_request", "message": "start_time must be before end_time"}}` | Empty or reversed window |
| 422 | `{"error": {"code": "invalid_replay_request", "message": "playback speed must be greater than zero"}}` | Speed of 0 or less |
| 422 | `{"error": {"code": "validation_error", ...}}` | Malformed body, such as a timestamp that doesn't parse |

The 404 and 400 responses use FastAPI's default `{"detail": ...}` body rather
than the `{"error": {...}}` envelope the other endpoints use. A rejected
request never changes the session.

## Monitoring

`GET /health/replay` reports open streams, stored and active sessions, frame
latency and error rates, and returns 503 when replay is unhealthy. See
[`Replay_Monitoring.md`](../architecture/Replay_Monitoring.md).
