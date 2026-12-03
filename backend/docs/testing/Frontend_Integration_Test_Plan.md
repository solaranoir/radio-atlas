# Frontend Integration Test Plan

Phase 3 Story 7.2. Covers the Phase 3 frontend: the timeline and replay
controls, replay on the globe, anomaly markers, and the statistics dashboard.
The scrubbing flow is diagrammed in
[`Analytics_Replay_Sequence_Diagrams.md`](../../../docs/architecture/Analytics_Replay_Sequence_Diagrams.md#timeline-scrubbing);
design decisions are in [`Timeline_Frontend.md`](./Timeline_Frontend.md).
Globe rendering, layers and camera are Phase 2 and covered by the existing
globe unit, e2e and visual tests.

## Scope

| Area | Code (under `frontend/src/`) |
|---|---|
| Timeline and playback controls | `timeline/TimelineScrubber.tsx`, `useTimeline.ts`, `time.ts`, `presentation.ts` |
| Replay on the globe | `replay/replayStore.ts`, `replayBuffer.ts`, `globeSource.ts`; `globe/components/GlobeRenderer.tsx` |
| Anomaly markers | `anomalies/` (timeline lane, globe overlay, popovers) |
| Statistics dashboard | `statistics/` (filters, charts, sections, `useStatistics.ts`) |
| API clients | `api/timeline.ts`, `replay.ts`, `observations.ts`, `anomalies.ts`, `statistics.ts` |
| Views | `App.tsx`, `appView.ts`, `AppNav.tsx` |

## Test levels

| Level | Tool | Runs against | Purpose |
|---|---|---|---|
| Unit | Vitest | Pure functions and stores | Time arithmetic in microseconds, buffers, filters, scales, correlation |
| Component | Vitest + React Testing Library (jsdom) | Components and hooks with API modules or `fetch` mocked, and a fake WebSocket | Control availability, request sequencing, loading and error states, accessibility |
| End-to-end | Playwright (Chromium) | The real app on the Vite dev server; API and replay WebSocket mocked in the browser (`tests/e2e/helpers/mockBackend.ts`) | Replay-to-globe synchronization and slow-network behaviour in a real browser |
| Visual | Playwright screenshots | The globe with fixed data | Rendering regressions (Phase 2 baselines) |

## Risks

| Risk | Consequence | Guarded by |
|---|---|---|
| Rapid scrubbing sends a request per movement, or applies an older answer last | Server load; globe shows the wrong time | Debounce, serialized seek queue and latest-wins tests |
| Stream frames applied during a pending seek | Globe jumps back to the old time | Frames-ignored-while-seeking tests |
| Play enabled before the stream connects, or during a request | Clicks that do nothing; double requests | Control-availability tests |
| Replay buffer keeps reports outside the window | Globe shows stale reports | Trailing-window tests, unit and e2e |
| Expired session not recovered | Replay stops working until reload | 404-recreate and 1008-close tests |
| Obsolete responses overwrite newer ones | Wrong range or filters shown | Abort-and-ignore tests for timeline, anomalies and statistics |
| Slow network leaves the UI blank or frozen | Users think the app is broken | Slow-network e2e tests |
| Lost precision converting timestamps | Seeks land on the wrong instant | Microsecond `bigint` tests |
| Colour-only meaning or missing labels | Inaccessible charts and markers | Table views, accessible names, keyboard tests |

## Test inventory

### Playback controls and timeline

| Requirement | Tests |
|---|---|
| Play and speed enabled only after a seek and a connected stream; locked during a pending seek or play request; failed play can be retried | `timeline/PlaybackControls.test.tsx` |
| Streamed frames move the time, cursor and slider; frames from another session or outside the range ignored; end of history disables Play; server-confirmed speed shown; lost stream while paused | `PlaybackControls.test.tsx` |
| Marker and density placement, zoom without seeking, full-screen dialog and focus return, busy periods, anomaly lane clustering, empty and error states | `timeline/TimelineScrubber.test.tsx` |
| Obsolete timeline responses ignored; seeks serialized with the latest target kept; one session recreation on 404; reconnect backoff capped at 15 s; frames buffered and stale ones dropped; Return to live closes the stream | `timeline/useTimeline.test.tsx` |
| Microsecond arithmetic, zoom ranges, formatting | `timeline/time.test.ts`, `presentation.test.ts` |

### Replay on the globe

| Requirement | Tests |
|---|---|
| Trailing window of at least 15 minutes; dedupe, order, limit | `replay/replayBuffer.test.ts` |
| Store ignores frames outside replay and never moves backwards | `replay/replayStore.test.ts` |
| Globe uses live reports and the wall clock, or the replay buffer and the replay time | `replay/globeSource.test.ts` |
| A seek puts earlier reports on the globe; streamed frames add reports and age old ones out; globe filters apply in replay; pause and speed reach the server; end of history; Return to live restores live reports | `tests/e2e/replay.e2e.spec.ts` |

### Anomalies

| Requirement | Tests |
|---|---|
| Events for a range, truncation at the page limit, obsolete responses ignored | `anomalies/useAnomalyEvents.test.tsx` |
| Globe queries the replay hour or the last two hours; only located station events are placed; events active at the replay time | `anomalies/useGlobeAnomalies.test.tsx` |
| Overlay chips, popovers, Escape and focus return, load errors | `GlobeAnomalyOverlay.test.tsx`, `AnomalyPopover.test.tsx`, `presentation.test.ts` |

### Statistics dashboard

| Requirement | Tests |
|---|---|
| Statistics for the default 24 hours; every chart as a table; band, mode, range, end-day and solar filters reach the requests; station lookup and clear; refresh; failed and empty sections | `statistics/StatisticsDashboard.test.tsx` |
| Loading placeholders; previous charts kept while a slow filter change loads; station and solar failures isolated to their cards; end day limited to today | `StatisticsDashboard.test.tsx` |
| Sections load in parallel, refetch only what changed, abort obsolete requests, keep the last good data on failure | `statistics/useStatistics.test.tsx` |
| Line, bar and scatter charts: keyboard crosshair, gaps, tooltips, nearest point, sizing, load states | `statistics/charts/charts.test.tsx` |
| Aggregation, correlation, scales and query building | `aggregate.test.ts`, `correlation.test.ts`, `scale.test.ts`, `filters.test.ts` |

### API clients and views

| Requirement | Tests |
|---|---|
| Exact UTC ranges, cursors and abort signals; replay create and seek with microsecond precision; failures surfaced | `api/timeline.test.ts`, `observations.test.ts`, `anomalies.test.ts`, `statistics.test.ts` |
| View chosen from the URL hash; navigation marks the current view | `App.test.tsx` |

### Slow network

Each request is delayed by 2.5 s in the browser (`tests/e2e/slowNetwork.e2e.spec.ts`):

- The globe and its filters work while the timeline loads.
- A slow seek shows "Setting replay time…" and holds Play until it lands.
- Rapid slider moves send at most two seeks, ending at the latest position.
- Play works while the reports before the replay time are still loading.
- A dropped stream shows "Buffering" and recovers on reconnect.
- Slow play requests lock the controls until the server answers.
- The dashboard shows loading states and keeps old charts while refiltering.

## Gaps

- **Visual tests are not in CI.** Frontend CI (`.github/workflows/frontend.yml`)
  runs lint, build, Vitest and the e2e tests on every change under
  `frontend/`, but not the visual tests. Their baselines need refreshing
  (`npm run test:visual:update`, after confirming the current rendering is
  expected) before they can run in CI.
- **No full-stack browser test.** The e2e tests mock the API and the replay
  stream, so a mismatch between the frontend and the real backend contract
  would not fail them. Backend API tests and frontend client tests cover each
  side of the contract separately.
- **Chromium only.** Firefox and Safari are not tested.
- **Slow network is simulated with per-request delays**, not bandwidth or
  packet loss, so large responses are not slowed in proportion to their size.
- **Known accessibility issue:** the dashboard's Band and Mode selects include
  their option text in the accessible name (the FilterSelect label issue).

## How to run

From the repository root:

```sh
# Lint, build, unit and component tests with coverage (85% threshold on Phase 3 code)
docker compose -f docker-compose.frontend-tests.yml run --build --rm tests

# Browser end-to-end tests, including replay and slow-network specs
docker compose -f docker-compose.frontend-e2e.yml run --build --rm e2e
```

Frontend CI runs the same checks (`npm run test:ci`, then `npm run test:e2e`
with retries off) on pull requests that touch `frontend/`.

Without Docker, from `frontend/`: `npm run lint`, `npm run build`,
`npm run test:coverage`, `npm run test:e2e`, `npm run test:visual`.

## Exit criteria

- Lint and build pass; all Vitest tests pass with at least 85% line, function
  and statement coverage of the Phase 3 code listed in
  `frontend/Dockerfile.test`.
- All Playwright e2e tests pass without retries.
- Any new control or loading state adds a component test, and any change to
  how replay reaches the globe adds or updates an e2e case.
