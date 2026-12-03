# Replay Engine Test Plan

Phase 3 Story 7.2, updating the Story 3.5 verification plan. Covers replay
sessions (state, persistence, expiry), the WebSocket stream that plays them,
and the REST API. The flows are diagrammed in
[`Analytics_Replay_Sequence_Diagrams.md`](../../../docs/architecture/Analytics_Replay_Sequence_Diagrams.md#replay-session-lifecycle);
the design is in [`Replay_Architecture.md`](../architecture/Replay_Architecture.md).
The timeline UI that drives replay is covered by
[`Frontend_Integration_Test_Plan.md`](./Frontend_Integration_Test_Plan.md).

## Scope

| Area | Code |
|---|---|
| Session state machine | `app/replay/session/models.py` |
| Service and persistence | `app/replay/session/service.py`, `persistence.py` |
| Expiry | `app/replay/session/expiry.py` |
| Streaming | `app/replay/streaming/tick.py`, `coordinator.py`, `prefetch.py`, `source.py`, `queries.py` |
| API | `app/api/routes/replay.py`: `POST/GET/PATCH /api/v1/replay/sessions`, WebSocket `/sessions/{id}/stream` |

## Risks

| Risk | Consequence | Guarded by |
|---|---|---|
| Invalid transitions (play after completion, seek out of window) | Stuck or corrupt sessions, or 500 errors | State and seek boundary matrix; 422 API tests |
| A rejected request changes the session | Position or speed silently altered | Atomic rejected-seek and rejected-speed tests |
| Fractional speed or long playback drifts | Replay ends early or late | Fractional-tick accumulation tests at 0.25x–16x |
| Window edges duplicated or skipped | Reports shown twice or missing | Half-open window tests through the real WebSocket |
| Several reports at the same timestamp across a page boundary | Reports lost between pages | Keyset pagination on equal timestamps |
| Stale prefetched page used after a seek | Reports from the old position | Prefetch-cleared-on-seek tests |
| State held in one API process | Sessions break across instances or restarts | Lifecycle across independent database sessions |
| Sessions interfere with each other | Wrong positions or speeds | 32 concurrent lifecycles |
| Sessions never cleaned up | `replay_sessions` grows without bound | Expiry and cleanup-job tests |

## Test inventory

| Requirement | Tests |
|---|---|
| Sessions start paused at the start; empty or reversed windows rejected | `tests/unit/replay/session/test_models.py` |
| Play, pause, seek, speed and completion transitions; repeated controls are no-ops that keep `updated_at` | `test_models.py` |
| Seek boundaries: microsecond precision, inclusive ends, one microsecond outside rejected, rejected seek changes nothing | `tests/unit/replay/session/test_playback_matrix.py` |
| Fractional ticks finish exactly at the end; speed, pause and resume affect only later ticks | `test_playback_matrix.py` |
| Advance moves `elapsed x speed`, clamps at the end and completes; negative elapsed and non-positive or NaN speed rejected | `test_models.py` |
| Service loads, updates, persists and commits each action | `tests/unit/replay/session/test_service.py` |
| Upsert, reload and delete-before-cutoff against PostgreSQL | `tests/integration/replay/session/test_persistence.py` |
| Expiry cutoff from the TTL; non-positive TTL rejected | `tests/unit/replay/session/test_expiry.py` |
| Cleanup job deletes and commits, rolls back without raising on failure, runs at startup and then on the interval; the worker starts it with the configured TTL; the TTL setting must be positive | `test_expiry.py`, `tests/unit/ingestion/test_worker.py`, `tests/unit/test_ingestion_settings.py` |
| Tick advances a playing session and fetches its window; paused sessions are not advanced; a deleted session ends the tick; a seek clears the prefetch | `tests/unit/replay/streaming/test_tick.py` |
| Coordinator fetches every page in a window, clamps at the end, clears on seek | `tests/unit/replay/streaming/test_coordinator.py` |
| Prefetcher buffers the next page and reuses it only for the same window and cursor | `tests/unit/replay/streaming/test_prefetch.py` |
| Keyset paging, including equal timestamps across a page boundary; rollup activity buckets | `tests/unit/replay/streaming/test_source.py`; integration `tests/integration/replay/streaming/test_source.py` |
| API: create 201, get and 404, each PATCH action, missing position or speed 400, unknown action 400; WebSocket accepts, closes 1008 for a missing session, streams a tick | `tests/unit/api/test_replay.py` |
| Empty window, seek outside the window and speed <= 0 return 422 `invalid_replay_request`; against PostgreSQL, rejected requests leave the session unchanged | `test_replay.py`, `tests/integration/replay/test_lifecycle.py` |
| Full HTTP lifecycle across independent database sessions at 0.25x–16x, completion and restart, expiry visible as 404 | `tests/integration/replay/test_lifecycle.py` |
| Real WebSocket over seeded spots at 0.5x–2x: half-open frames, no duplicated boundary, end timestamp not emitted | `test_lifecycle.py` |
| 32 concurrent sessions across 8 workers stay isolated and persisted | `test_lifecycle.py` |

## Gaps

- **Two sockets on one session advance it twice per second.** Each WebSocket
  runs its own tick loop against the stored session. The frontend opens one
  socket per session, so this does not happen in practice, but no test pins
  the behaviour either way.
- **Deployed capacity is not measured.** The concurrent sample uses in-process
  ASGI requests. It does not measure network latency, Uvicorn capacity or many
  simultaneous WebSockets.
- **Frames have no sequence number.** Ordering relies on one socket per
  session; the client discards frames outside the session window or during a
  pending seek (frontend tests cover that side).

## How to run

The replay tests use the disposable `radio_atlas_replay_test` database; the
lifecycle fixture refuses any other database name because it commits and
expires sessions. Do not run them with pytest-xdist: expiry deletes every stale
session in the database.

```sh
set -a; . ./.env.example; set +a
docker compose -p radio-atlas-replay -f docker-compose.replay-tests.yml run --build --rm tests \
  /bin/sh -ec 'alembic upgrade head && pytest -q --cov=app.replay --cov-report=term-missing --cov-fail-under=85 \
    tests/unit/replay tests/unit/api/test_replay.py tests/integration/replay'
docker compose -p radio-atlas-replay -f docker-compose.replay-tests.yml down --volumes
```

For a larger independent-session load sample:

```sh
REPLAY_LOAD_SESSIONS=128 REPLAY_LOAD_WORKERS=16 \
  docker compose --env-file .env.example -p radio-atlas-story35 \
  -f docker-compose.replay-tests.yml run --rm tests
```

Each load lifecycle performs create, speed, seek, play, committed advancement, pause,
and fetch. The harness asserts correctness and prints total duration, completed sessions
per second, lifecycle p95 and maximum latency. The clock measures whole lifecycles,
including worker request scheduling. It uses in-process ASGI requests and real database
connections; it does not measure deployment network latency, Uvicorn capacity, concurrent
WebSocket capacity, or same-session competing writers. No timing thresholds are asserted
before establishing a reproducible baseline. Session counts are bounded to 1–1000 and
workers to 1–64. Do not run these integration tests with pytest-xdist: expiry operates on
all stale sessions in the disposable database.

## Exit criteria

- All tests above pass in Docker and in backend CI.
- `app.replay` statement coverage stays at or above 85%.
- Any change to the state machine adds a case to the boundary matrix.

## History: Story 3.5 validation record

On 2026-10-03, Docker client discovery succeeded but server access failed:
`permission denied while trying to connect to the docker API at
unix:///Users/kellysimer/.docker/run/docker.sock`.

Ruff formatting and lint checks were run using the already installed formatter, without
installing host dependencies. Python syntax, Compose configuration validation and Git whitespace checks also passed.

On 2026-10-04, the developer ran the isolated Docker command above and supplied its
terminal output. The image built successfully, PostgreSQL became healthy, and all three
migrations completed, including replay session revision `8aab0b72d8f1`.

- **Tests:** 124 passed in 6.08 seconds, with one non-failing Starlette TestClient
  deprecation warning about `httpx`.
- **Replay statement coverage:** 97.56%, exceeding the required 85%.
- **Concurrent lifecycle sample:** 32 sessions across 8 workers; duration 1.967 seconds,
  throughput 16.268 sessions/second, lifecycle p95 0.563 seconds, maximum 0.614 seconds.

```text
replay_load sessions=32 workers=8 duration_s=1.967 sessions_per_s=16.268 lifecycle_p95_s=0.563 lifecycle_max_s=0.614
```

This developer-executed run satisfies Story 3.5's acceptance criterion that replay tests
pass. These timings represent one in-process ASGI/database sample, not deployed network
or concurrent WebSocket performance. Agent-side Docker access remains restricted; the
runtime evidence comes from the supplied developer output.
