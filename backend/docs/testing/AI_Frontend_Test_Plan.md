# AI Frontend Test Plan

Phase 4 Story 8.4. How the frontend's AI-backed views are tested: the
Forecasts view and the globe's "Next hours" card (Story 8.2), and the QSO
Story panel (Story 8.3). **No test calls a model or the real API.**
Component tests stub `fetch`, and browser tests answer every request with
fixtures (`frontend/tests/e2e/helpers/mockAi.ts`).

## Running them

From `frontend/`:

```sh
npm run test:ci                 # component tests, with the coverage gate
npm run test:e2e                # Playwright, against the dev server
```

`test:ci` includes `src/forecasts/**`, `src/stories/**`,
`src/api/forecasts.ts` and `src/api/qsoStories.ts` in the 85% coverage
gate (lines, functions, statements). CI runs both on every pull request.

## Component tests (Vitest, jsdom)

| Area | File | What it checks |
| --- | --- | --- |
| Forecast API client | `src/api/forecasts.test.ts` | Repeated `band` parameters, optional mode, station requests; 422 messages passed on; other errors kept generic |
| Presentation | `src/forecasts/presentation.test.ts` | Probability steps and colours; best-hours text, including runs at the end, low confidence and no opening; tooltip lines with and without a range |
| URL state | `src/forecasts/filters.test.ts` | Defaults, invalid values ignored, every setting round-trips through the hash |
| Row order | `src/forecasts/rows.test.ts` | Bands by wavelength (never by probability), unavailable rows kept, band chips |
| Forecasts view | `src/forecasts/ForecastsView.test.tsx` | Grid rows and messages; detail selection by click and keyboard; URL-driven controls and Back; station lookup, unknown and invalid stations; load failure and retry; stale data; table views; models without a range; nothing forecastable |
| Charts | `src/forecasts/charts.test.tsx` | Columns on a fixed axis with confidence lines; range areas with gaps; the "open" threshold; keyboard and pointer tooltips |
| Globe card | `src/forecasts/NextHoursCard.test.tsx` | Best hours for every band, one band's strip, unavailable and unknown bands, links, errors |
| Story API client | `src/api/qsoStories.test.ts` | `expand=evidence`, regenerate flag, flag bodies, error codes in words |
| Story panel | `src/stories/StoryPanel.test.tsx` | AI text apart from evidence; citation markers open and focus evidence; evidence detail and replay; unavailable and previous results; regenerate; flagging, its errors and focus; stories switched off; Escape |
| Entry points | `src/anomalies/GlobeAnomalyOverlay.test.tsx`, `src/timeline/TimelineScrubber.test.tsx` | "Explain this" opens the story, Close returns focus, evidence replays from the timeline |

## Browser tests (Playwright, Chromium)

| File | What it checks |
| --- | --- |
| `tests/e2e/forecasts.e2e.spec.ts` | Overview rows, detail, keyboard tooltips, horizon in the URL, Back |
| `tests/e2e/stories.e2e.spec.ts` | **Evidence navigation end to end:** a citation opens and focuses its evidence; flags reach the API; evidence from the timeline seeks replay; the 503 state and retry |
| `tests/e2e/aiStates.e2e.spec.ts` | **Loading and error states** with 2.5 s responses: forecast loading with usable controls, the old grid kept while reloading, failure and retry; the globe usable while its forecast card loads, and the card's link; a slow story closed mid-request then served; evidence shown alone when no story can be written |

Requests from the dev server may be sent twice, because React StrictMode runs
effects twice and aborts the first. Tests that count requests allow for this.

## Not covered here

- **Real model output.** How Claude Haiku 5.5 actually writes stories is
  measured in the paid evaluation (#239), not in frontend tests.
- **Visual regression snapshots** for the new views. Layouts were checked
  by rendering them in Chromium at 1440 px and 390 px wide. Snapshot tests
  can be added with `npm run test:visual:update` once the design settles.
- **Screen readers.** Tests check roles, names, focus and live regions; no
  screen reader was run.
