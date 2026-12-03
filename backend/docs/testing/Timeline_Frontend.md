# Story 4.3: timeline scrubbing

The Radio Weather Globe's existing activity panel now includes a historical
timeline. The native range input supports pointer interaction, arrow keys,
Home, and End. Density bars have an accessible text list; marker buttons seek
to their UTC timestamp. Zoom and full-history navigation fetch new density
without changing playback position.

Following manual usability feedback on 2026-10-09, the pane now provides an
**Expand timeline** action opening a full-screen native modal dialog. Escape
and the close button return to the dock with selection preserved and keyboard
focus restored. The background is inert while the dialog is open.

The graph has five readable UTC date/time ticks (three on narrow screens), a
legend, a selected-time cursor, and a selected-interval report count. **Show
less time** halves the visible duration; **Show more time** doubles it; **All
history** restores the complete range. Visible dates and duration explain
each change. Busy-period cards are directly actionable without opening raw
details. Optional report details use a formatted table rather than ISO strings.

## Integration decisions

- Load `/api/v1/timeline` with bounded density and event-page limits. Abort
  obsolete range queries and marker pages so slow responses cannot replace
  the current viewport.
- Keep UTC coordinates as integer microseconds. JavaScript `Date` is used for
  whole-second formatting only; interpolation and zoom use `bigint`, preserving
  endpoints and histories shorter than a millisecond.
- Debounce input for 150 milliseconds and serialize seek requests. Replace
  queued inputs with the most recent target while a request is in progress.
- Create a paused session spanning the available history on the first seek.
  Reuse it thereafter. A 404 triggers one session recreation and retry; other
  errors remain visible with a retry action. Backend expiry owns cleanup.
- Following additional manual feedback, visible Beginning/End and Play/Pause
  controls now complement keyboard Home/End. Speed can be real time, one minute
  per second, or one hour per second. The backend WebSocket stream advances
  the replay clock and updates the selected timestamp; connections retry after
  a disconnect. Policy/expiry closure requests a fresh seek rather than looping.
- Story 6.1 connects replay to the globe; see "Replay on the globe" below.

## Seek sequence

```mermaid
sequenceDiagram
    actor User
    participant UI as Timeline
    participant API as Timeline API
    participant Replay as Replay session API
    UI->>API: GET full history or visible range
    API-->>UI: density, bounds, markers and continuation
    User->>UI: Scrub or select marker
    UI->>UI: exact UTC interpolation and 150 ms debounce
    opt No active session
        UI->>Replay: POST full historical range
        Replay-->>UI: paused session
    end
    UI->>Replay: PATCH seek(position)
    Replay-->>UI: position and preserved playback state
    User->>UI: Zoom in/out
    UI->>API: GET narrowed/expanded range
    API-->>UI: updated density without replay seek
```

## Automated verification

Unit/component tests cover microsecond and pre-epoch timestamps, tiny history,
zoom clamping, exact terminal seek, input debouncing, request ordering, expiry,
failed requests, retries, stale results, marker continuation, and unmount cleanup.
API tests assert request URLs, signals, payloads, and error propagation.

Run from the repository root; no `.env` file or backend service is required:

```sh
docker compose -p radio-atlas-story43 -f docker-compose.frontend-tests.yml \
  run --build --rm tests
docker compose -p radio-atlas-story43 -f docker-compose.frontend-tests.yml down
```

Dependencies, lint, build, and Vitest execute inside the container. The image
requires 85% lines, statements, and functions coverage for the modified timeline
and API modules; fixture data is excluded from instrumentation.

Agent-side Docker execution remains blocked by socket permissions. TypeScript
type checks and ESLint were run with existing tools, without dependency installs.
New TypeScript files were formatted using the installed TypeScript printer.

On 2026-10-09, the developer executed the Docker command and supplied its
terminal output. ESLint and the production TypeScript/Vite build passed.
All 269 tests across 57 files passed in 10.22 seconds. Coverage for the
selected timeline and API modules was:

| Metric | Coverage |
| --- | --- |
| Statements | 96.89% |
| Branches | 85.71% |
| Functions | 92.50% |
| Lines | 96.80% |

All configured 85% aggregate coverage thresholds passed. These figures apply
to the selected modules, not the complete application. The build emitted a
non-failing warning about the 798.25 kB JavaScript chunk. Browser interaction
and manual checks against the real backend remain unexecuted; automated seek
integration uses mocked API responses. Runtime evidence is developer-supplied.

## Manual verification with the backend

The developer-supplied 269-test result above precedes the usability redesign.
New tests cover modal expansion, Escape dismissal, focus restoration, selection
preservation, visible axis labels, readable details, and date/duration formatting.
Type checking and ESLint pass for the revised UI, but Docker execution remains
blocked for the agent. Rerun the same Docker command before accepting the revision.

1. Start the API and frontend at the supported `http://localhost:5173` origin.
2. Choose **Expand timeline** under **Explore radio activity**. Check loading,
   readable UTC axis labels, the legend, selected time, busy periods, and
   the accessible count/marker lists. Empty history must have no scrub input.
3. Scrub with the pointer and keyboard. Check POST creates only the initial
   session and PATCH sends `action: seek` with the selected UTC position.
4. Click Beginning/End or press the Home/End keys while focusing the slider.
   The exact exclusive history endpoint is a valid terminal seek
   and the backend reports `completed`. Seeking backward returns it to paused.
5. Choose Show less time/Show more time and All history. Check the visible
   duration and dates change predictably. Confirm viewport changes issue GET
   requests without PATCH requests or losing the selected historical position.
6. Slow the network and scrub rapidly. Confirm the last target wins and stale
   zoom responses do not redraw the old viewport.
7. Disconnect the API; confirm actionable load/seek errors and retry recovery.
   Remove/expire the session; the next seek should recreate it once.
8. Tab through controls and seek with arrow keys/Home/End. Check visible focus,
   labels, timestamps, narrow screens, and screen-reader count details.
9. Close the full-screen view using its button and Escape. Confirm the selected
   time is preserved and focus returns to Expand timeline.

## Playback-control follow-up

Choose a time or click Beginning, wait for the replay connection, and click
Play. Confirm PATCH `action: play`, advancing stream timestamps and the Pause
button. Pause must stop the clock. Change speed to one hour per second and
confirm the clock advances accordingly. End completes the session; Beginning
allows replay again. The legend now uses Reports, Busy periods, and Selected
time. New tests exercise controls and valid/invalid stream frames plus reconnect.
These follow-up tests still require a fresh Docker run; earlier results do not
verify the updated controls.

## Replay on the globe (Story 6.1)

A confirmed seek switches the globe from live reports to replay. The timeline
owns the replay session and writes a small store (`src/replay/replayStore.ts`);
the globe reads it and draws either live reports or the replay buffer. No
backend changes.

- **Buffer.** The globe shows reports from a trailing window behind the replay
  time: 15 minutes, or two stream frames at fast speeds (two hours at one hour
  per second), capped at the newest 500 reports. Reports are deduplicated by id.
- **After a seek.** The globe loads that window from `GET /api/v1/observations`
  so it is not empty while paused. Stream frames then add reports as playback
  advances. A late load never moves the view backwards. If the load fails, an
  alert says so and playback still adds reports.
- **Frames.** Each stream frame's `observations` are merged into the buffer.
  Frames that arrive while a seek is pending are dropped, because the seek
  replaces their position. During a speed change, reports are kept, but the
  clock waits for the server's confirmation.
- **Filters.** The globe's time-range filter counts back from the replay time
  instead of the wall clock. Band, mode and region filters apply as usual.
- **Reconnect.** A lost stream retries after 1, 2, 4 and 8 seconds, then every
  15 seconds, and resets once connected. While playing, the timeline shows
  "Buffering: reconnecting to replay…". The server only advances the session
  while a stream is connected, so no historical time is skipped. An expired
  session (close code 1008) asks for a new seek.
- **Return to live** leaves replay and closes the stream. The server session
  expires on its own. The activity panel shows "Live" or "Replay · <time> UTC".

Known limit: the server sends every report in a frame's window, unpaged. At one
hour per second, one frame carries an hour of reports, which may be large on
production volumes. The client keeps only the newest 500.

## Anomalies on the globe and timeline (Story 6.2)

The globe and timeline show the backend detector's stored events from
`GET /api/v1/anomalies` (Story 5.4). The Phase 2 browser heuristic, which
flagged long-distance, high-SNR spots, has been removed, so "anomaly" means
the same thing in the UI and the API. Until scoring is enabled in production
(#98), both views are empty there.

- **Styling.** Severity sets the color (info violet, minor purple, major
  orange, critical rose) and the marker size, and is always written out as
  text. A downward triangle marks anomalies, distinct from the blue density
  bars and the yellow busy-period lines. Colors are in
  `src/anomalies/presentation.ts`.
- **Timeline.** A lane above the density chart loads events overlapping the
  visible range. Markers are grouped into slots at least 28px wide, measured
  with a ResizeObserver, so 24px targets never overlap even when an hour is a
  few pixels wide. Each marker's label gives the count, time span and most
  severe event. The marker for the replay time is outlined. Up to 500 events
  load; when the page is full, the timeline says so and suggests showing less
  time.
- **Globe.** During replay, the globe lists events active at the replay time.
  It queries once per replay hour, not every frame. When live, it lists events
  from the last two hours, since scoring lags the clock. Station events are
  drawn at the station, located from the reports on the globe or from
  `/api/v1/stations`. Band and solar events have no location, so they appear
  only in the overlay at the top left of the globe. The overlay follows the
  Anomalies layer toggle.
- **Popovers.** Marker and chip clicks open a non-modal detail card with the
  severity, type, dimension, explanation, time, robust z and score. It notes
  when the raw reports have aged out. Focus moves into the card; Escape or
  Close returns focus to the opener. Timeline cards offer "Replay from this
  time", which seeks to the earliest event in the marker.

## Statistics dashboard (Story 6.3)

The Statistics link in the header (`#/statistics`) opens a dashboard of the
computed statistics from the statistics API (`backend/docs/api/Statistics_API.md`).

- **Layout.** A row of filters sits above stat tiles (observations, busiest
  band, average SNR, and r for activity against the chosen solar measure),
  followed by the charts. Wide charts span the page; the busiest-bands and
  station charts sit side by side, and stack below 900px. At 390px nothing
  scrolls sideways.
- **Filters.** Time range (last 24 hours or 7 days in hourly buckets, last 30
  days in daily ones), an optional UTC end day, band, mode, solar measure and
  a station callsign. Every chart follows them, with one exception: station
  rollups are not split by band, so the station chart ignores band and mode
  and says so. Ranges end at the next bucket boundary, so the current partial
  hour or day is included. Refresh moves the range up to now.
- **Band activity.** Observations per hour or day for each band (all modes
  summed) on one axis, plus total observations per band with share and
  average SNR. A bucket with no reports on any band is drawn as a gap, not a
  zero, because that usually means ingestion stopped.
- **Station activity.** The 15 busiest stations (`limit=15`), with sent and
  received stacked, or one station when a callsign is entered.
- **Solar correlation.** The solar measure and radio observations as two
  charts on the same time axis, never one chart with two y scales. A scatter
  of the paired buckets follows, with r described in words ("Moderate
  negative relationship"). Below 3 paired buckets no r is reported, and a
  note says correlation is not causation.
- **Charts.** Hand-written SVG; no chart library was added. Each band keeps
  its own color when filters change. The colors are in
  `src/statistics/palette.ts`, validated for color-vision deficiency and 3:1
  contrast against the card surface. Line charts have a crosshair tooltip that
  lists every series. Bars and points have their own tooltips. Every chart
  can be read from the keyboard (focus it, then use the arrow keys,
  Home and End) and has a "Show table" view. While new data loads, the
  previous chart stays dimmed. A failed load shows an error above it.

### Verification

- Unit and component tests: `src/statistics/**`, `src/api/statistics.test.ts`
  and `src/App.test.tsx`, run by `docker-compose.frontend-tests.yml`.
  Coverage includes these paths.
- Backend: `tests/unit/api/test_statistics.py`,
  `tests/unit/analytics/statistics/test_service.py` (the batched band series
  must match per-bucket results, including gaps) and
  `tests/integration/analytics/test_statistics.py` (busiest-station ranking
  against Postgres).
- Manual check against a real backend: seed three days of spots on the five
  bands, Kp every 30 minutes and hourly solar flux; run the hourly and daily
  backfills; then open `#/statistics`. Check the 24-hour view, the hover and
  focus tooltips, the 10m filter, the 30-day daily view, a callsign lookup,
  the 390px layout, and the link back to the globe.
- The globe header now carries the Globe/Statistics links. Update the visual
  snapshots on a Mac with `npm run test:visual:update` and review the diff.
