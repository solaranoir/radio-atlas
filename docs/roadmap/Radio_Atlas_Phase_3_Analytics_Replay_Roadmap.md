# SolaraSphere: Radio Atlas

# Phase 3 Engineering Roadmap: Analytics and Replay (Weeks 6--7)

**Version:** 1.0

------------------------------------------------------------------------

## Sprint Theme

*From live observations to historical insight: statistics, time travel, and anomaly awareness.*

The objective of Phase 3 is to turn the accumulated observation history from
Phase 1 and the live Radio Weather Globe from Phase 2 into an analytical
platform. By the end of this phase, the system should compute meaningful
propagation and solar statistics, allow users to replay historical activity
on a timeline, and automatically surface anomalous conditions.

------------------------------------------------------------------------

## Goals

-   Implement statistics computation
-   Implement the replay engine
-   Implement the timeline UI
-   Implement anomaly detection

------------------------------------------------------------------------

## Checkpoint

-   Historical playback demo

------------------------------------------------------------------------

## Documentation Requirements

-   Sequence diagrams
-   Test plans

------------------------------------------------------------------------

# Epic 1: Analytics Data Foundations

## Story 1.1: Design the aggregation schema

### Acceptance Criteria

-   Rollup tables support all Phase 3 query patterns

### Tasks

-   Design hourly rollup tables
-   Design daily rollup tables
-   Design per-band aggregate tables
-   Design per-station aggregate tables
-   Document rollup schema

------------------------------------------------------------------------

## Story 1.2: Implement aggregation jobs

### Acceptance Criteria

-   Rollups stay in sync with raw observations

### Tasks

-   Implement hourly rollup job
-   Implement daily rollup job
-   Implement backfill job for historical data
-   Implement incremental refresh logic
-   Implement job scheduling

------------------------------------------------------------------------

## Story 1.3: Create database migrations for analytics tables

### Acceptance Criteria

-   Migrations execute successfully against the Phase 1 schema

### Tasks

-   Configure Alembic revisions
-   Create rollup table migrations
-   Create supporting indexes
-   Create rollback procedures

------------------------------------------------------------------------

## Story 1.4: Test the aggregation pipeline

### Acceptance Criteria

-   Aggregation tests pass

### Tasks

-   Test hourly rollup accuracy
-   Test daily rollup accuracy
-   Test backfill correctness
-   Test idempotency of reruns

------------------------------------------------------------------------

# Epic 2: Statistics Engine

## Story 2.1: Define statistical metrics

### Acceptance Criteria

-   Core propagation and solar metrics are defined

### Tasks

-   Define band-opening metrics
-   Define signal-quality metrics
-   Define station-activity metrics
-   Define solar-condition correlations
-   Document metric definitions

------------------------------------------------------------------------

## Story 2.2: Implement the statistics computation pipeline

### Acceptance Criteria

-   Metrics are computed from aggregated data

### Tasks

-   Implement `StatisticsService`
-   Implement band-opening calculations
-   Implement signal-quality calculations
-   Implement activity-level calculations
-   Implement caching for computed statistics

------------------------------------------------------------------------

## Story 2.3: Create the statistics API

### Acceptance Criteria

-   Statistics are accessible via the API

### Tasks

-   Implement `GET /api/v1/statistics/bands`
-   Implement `GET /api/v1/statistics/stations`
-   Implement `GET /api/v1/statistics/solar-correlation`
-   Support date-range filtering
-   Support band and station filtering

------------------------------------------------------------------------

## Story 2.4: Test the statistics engine

### Acceptance Criteria

-   All statistics tests pass

### Tasks

-   Write unit tests for each metric
-   Write integration tests against seeded historical data
-   Test edge cases with sparse data
-   Test caching behavior

------------------------------------------------------------------------

# Epic 3: Replay Engine Architecture

## Story 3.1: Define replay engine contracts

### Acceptance Criteria

-   Replay behavior is defined independent of data source

### Tasks

-   Define `ReplaySession` contract
-   Define playback state machine
-   Define time-window semantics
-   Document replay architecture
-   Create replay sequence diagrams

------------------------------------------------------------------------

## Story 3.2: Implement time-windowed data retrieval

### Acceptance Criteria

-   Historical observations can be streamed by time window

### Tasks

-   Implement windowed observation queries
-   Implement efficient pagination for large windows
-   Implement pre-fetching for smooth playback
-   Optimize queries against rollup tables

------------------------------------------------------------------------

## Story 3.3: Implement playback state management

### Acceptance Criteria

-   Replay sessions track position and speed correctly

### Tasks

-   Implement play, pause, and seek
-   Implement variable playback speed
-   Implement session persistence
-   Implement session expiry and cleanup

------------------------------------------------------------------------

## Story 3.4: Implement the replay API

### Acceptance Criteria

-   Replay sessions are controllable via the API

### Tasks

-   Implement `POST /api/v1/replay/sessions`
-   Implement `GET /api/v1/replay/sessions/{id}`
-   Implement `PATCH /api/v1/replay/sessions/{id}`
-   Implement WebSocket streaming for playback frames

------------------------------------------------------------------------

## Story 3.5: Test the replay engine

### Acceptance Criteria

-   Replay tests pass

### Tasks

-   Write unit tests for the state machine
-   Write integration tests for session lifecycle
-   Test playback at varying speeds
-   Test seek accuracy
-   Load test concurrent replay sessions

------------------------------------------------------------------------

# Epic 4: Timeline API and Scrubbing

## Story 4.1: Design the timeline data model

### Acceptance Criteria

-   Timeline data supports scrubbing across the full history

### Tasks

-   Design timeline density buckets
-   Design event markers for notable activity
-   Document timeline data contract

------------------------------------------------------------------------

## Story 4.2: Implement the timeline API

### Acceptance Criteria

-   Timeline data is accessible via the API

### Tasks

-   Implement `GET /api/v1/timeline`
-   Support zoom-level-aware bucket resolution
-   Support event marker retrieval
-   Support date-range queries

------------------------------------------------------------------------

## Story 4.3: Implement timeline scrubbing on the frontend

### Acceptance Criteria

-   Users can scrub the timeline and drive replay position

### Tasks

-   Build the timeline scrubber component
-   Connect scrubbing to `ReplaySession` seek
-   Render density and event markers
-   Implement zoom in and out on the timeline

------------------------------------------------------------------------

## Story 4.4: Test the timeline feature

### Acceptance Criteria

-   Timeline tests pass

### Tasks

-   Test bucket resolution at multiple zoom levels
-   Test marker placement accuracy
-   Test scrubbing-to-seek synchronization
-   Write frontend component tests

------------------------------------------------------------------------

# Epic 5: Anomaly Detection

## Story 5.1: Research anomaly detection approaches

### Acceptance Criteria

-   A detection approach is selected and documented

### Tasks

-   Research threshold-based detection
-   Research statistical baseline methods
-   Evaluate approaches against historical data
-   Document the selected approach and rationale

------------------------------------------------------------------------

## Story 5.2: Implement baseline modeling

### Acceptance Criteria

-   Expected behavior baselines exist per band and station

### Tasks

-   Implement rolling baseline calculation
-   Implement seasonal and diurnal adjustments
-   Implement baseline storage and refresh

------------------------------------------------------------------------

## Story 5.3: Implement anomaly scoring

### Acceptance Criteria

-   Observations are scored against their baseline

### Tasks

-   Implement deviation scoring
-   Implement anomaly classification (solar, propagation, station)
-   Implement severity levels
-   Implement anomaly persistence

------------------------------------------------------------------------

## Story 5.4: Create the anomaly API

### Acceptance Criteria

-   Anomalies are accessible via the API

### Tasks

-   Implement `GET /api/v1/anomalies`
-   Support filtering by type and severity
-   Support date-range filtering
-   Link anomalies to source observations

------------------------------------------------------------------------

## Story 5.5: Test anomaly detection

### Acceptance Criteria

-   All anomaly detection tests pass

### Tasks

-   Write unit tests for baseline calculation
-   Write unit tests for scoring logic
-   Test against known historical anomalies
-   Test false-positive rate on stable data

------------------------------------------------------------------------

# Epic 6: Replay and Analytics Frontend Integration

## Story 6.1: Build replay playback controls

### Acceptance Criteria

-   Users can control replay from the Radio Weather Globe

### Tasks

-   Build play, pause, and speed controls
-   Connect controls to the replay session API
-   Integrate playback frames with the existing globe renderer
-   Handle WebSocket reconnect and buffering

------------------------------------------------------------------------

## Story 6.2: Highlight anomalies on the globe and timeline

### Acceptance Criteria

-   Anomalies are visually distinguishable during replay

### Tasks

-   Design anomaly marker styling
-   Render anomaly markers on the globe
-   Render anomaly markers on the timeline
-   Implement anomaly detail popovers

------------------------------------------------------------------------

## Story 6.3: Build the statistics dashboard

### Acceptance Criteria

-   Users can view computed statistics in the UI

### Tasks

-   Design dashboard layout
-   Build band-activity charts
-   Build station-activity charts
-   Build solar-correlation charts
-   Implement dashboard filtering controls

------------------------------------------------------------------------

## Story 6.4: Test the frontend integration

### Acceptance Criteria

-   Frontend integration tests pass

### Tasks

-   Write component tests for playback controls
-   Write component tests for the dashboard
-   Test end-to-end replay-to-globe synchronization
-   Test responsiveness under slow network conditions

------------------------------------------------------------------------

# Epic 7: Documentation

## Story 7.1: Produce sequence diagrams

### Acceptance Criteria

-   Key flows are diagrammed

### Tasks

-   Diagram the replay session lifecycle
-   Diagram the aggregation pipeline
-   Diagram the anomaly detection pipeline
-   Diagram timeline scrubbing interaction

------------------------------------------------------------------------

## Story 7.2: Write test plans

### Acceptance Criteria

-   Test plans cover all new subsystems

### Tasks

-   Write the statistics engine test plan
-   Write the replay engine test plan
-   Write the anomaly detection test plan
-   Write the frontend integration test plan

------------------------------------------------------------------------

## Story 7.3: Update API documentation

### Acceptance Criteria

-   New endpoints are fully documented

### Tasks

-   Document statistics endpoints
-   Document replay endpoints
-   Document timeline endpoints
-   Document anomaly endpoints
-   Add example payloads

------------------------------------------------------------------------

# Epic 8: Observability and Performance

## Story 8.1: Implement structured logging for analytics jobs

### Acceptance Criteria

-   Aggregation and detection jobs emit structured logs

### Tasks

-   Log job start and completion
-   Log record counts processed
-   Log job duration
-   Log errors and retries

------------------------------------------------------------------------

## Story 8.2: Monitor replay performance

### Acceptance Criteria

-   Replay session health can be observed

### Tasks

-   Create `GET /health/replay`
-   Track active session counts
-   Track playback frame latency
-   Alert on session error rates

------------------------------------------------------------------------

## Story 8.3: Load test the platform

### Acceptance Criteria

-   The platform performs acceptably under historical data volumes

### Tasks

-   Load test aggregation over full observation history
-   Load test concurrent replay sessions
-   Load test the statistics API under concurrent load
-   Document performance baselines

------------------------------------------------------------------------

# Phase 3 Definition of Done

-   Aggregation pipeline implemented
-   Statistics engine implemented and tested
-   Replay engine implemented and tested
-   Timeline API and scrubbing implemented
-   Anomaly detection implemented and tested
-   Replay integrated with the Radio Weather Globe
-   Statistics dashboard implemented
-   Sequence diagrams completed
-   Test plans completed
-   API documentation updated
-   Unit tests passing
-   Integration tests passing
-   Load tests passing
-   Historical playback demo functioning

------------------------------------------------------------------------

## Estimated Effort

-   Duration: 2 weeks (10 working days)
-   Estimated engineering effort: 80 to 120 hours

------------------------------------------------------------------------

## Expected Repository Artifacts

``` text
backend/
├── analytics/
│   ├── aggregation/
│   ├── statistics/
│   └── anomalies/
├── replay/
│   ├── session/
│   └── streaming/
├── api/
└── models/

frontend/
├── components/
│   ├── Timeline/
│   ├── ReplayControls/
│   └── StatisticsDashboard/
└── integration/
    └── globe-replay-bridge/

docs/
├── architecture/
│   └── Sequence_Diagrams.md
├── testing/
│   └── Test_Plans.md
└── api/
    └── OpenAPI.md
```
