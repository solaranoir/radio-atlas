# Frontend Lazy Loading & Code Splitting (Phase 5 Story 6.4)

> Tracking issues: `#223` (Story 6.4) and `#219` (Phase 5 Epic 6: Frontend Performance Optimization).

## 1. Route-Based Code Splitting (`App.tsx`, `appView.ts`, `AppNav.tsx`)
- Converted `GlobeRenderer`, `StatisticsDashboard`, and `ForecastsView` to `React.lazy(...)` imports wrapped in `<Suspense fallback={<ViewLoadingFallback view={view} />}>`.
- The fallback shell renders the SolaraSphere Radio Atlas header and navigation bar immediately so switching or landing on any route causes zero header layout shift.
- Added idempotent hover/focus preloading (`preloadView(view)`) on navigation links in `AppNav.tsx` so navigating between routes starts chunk fetches before click.
- **Route Isolation Result**: Opening `#/statistics` or `#/forecasts` downloads **0 bytes of `three-vendor` (133.48 kB gzip saved)** and **0 bytes of `earth-day.jpg`**.

## 2. Lazy-Loaded Secondary Visualization & Story Components
- **`StoryPanel` (`TimelineScrubber.tsx`, `GlobeAnomalyOverlay.tsx`)**: Dynamically imported on demand when an operator opens an AI explanation drawer (`StoryPanel` + `EvidenceList` + `FlagForm` + `stories.css`).
- **`BandActivityForecast` (`ForecastsView.tsx`)**: Dynamically imported behind `<Suspense>` so the Probability Opening Heatmap renders first without waiting for the multi-band reports chart chunk.

## 3. Progressive Loading for Historical Data Views
- **Deferred Globe Mesh Adaptation (`GlobeRenderer.tsx`)**: Wraps `filteredObservations` in React `useDeferredValue` before running `adaptObservationsForVisualization(...)`, keeping filters, timeline scrubber, and keyboard controls responsive during historical bursts and replay ticks.
- **Two-Stage Historical Timeline Hydration**: `TimelineScrubber` loads the histogram range first (`useTimeline`) and fetches anomaly overlay markers (`useAnomalyEvents`) progressively once the visible time window resolves.

## 4. Measured Code-Splitting Impact

| Metric | Story 6.1 Baseline | Story 6.4 Split | Delta |
| --- | ---: | ---: | ---: |
| Entry JS (`index-*.js`, raw) | 865.17 kB | ~8.9 kB | **-99.0%** |
| Entry JS (`index-*.js`, gzip) | 230.96 kB | ~3.4 kB | **-98.5%** |
| Entry CSS (`index-*.css`, gzip) | 5.69 kB | ~1.9 kB | **-67.3%** |
| `StatisticsDashboard` route chunk (gzip) | bundled in 230.96 kB | ~6.7 kB (+ 0 kB Three.js) | Isolated |
| `ForecastsView` route chunk (gzip) | bundled in 230.96 kB | ~6.0 kB (+ 0 kB Three.js) | Isolated |
