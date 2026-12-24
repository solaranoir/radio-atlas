# Frontend Performance Baseline & Profiling Report (Phase 5 Story 6.1)

> Tracking issues: `#220` (Story 6.1) and `#219` (Phase 5 Epic 6: Frontend Performance Optimization).

## 1. Initial Load & Bundle Composition Profile

Measured on production build (`npm run build && npm run perf:bundle`, Vite 8.2.2 / Rolldown):

| Category | Asset | Raw Size | Gzip Size | Notes |
| --- | --- | ---: | ---: | --- |
| `image` | `textures/earth/earth-day.jpg` | 1,578.37 kB | 1,462.54 kB | 5400×2700 baseline JPEG (~58.3 MB uncompressed RGBA GPU VRAM; exceeds 4096px `MAX_TEXTURE_SIZE` on constrained GPUs) |
| `entry-js` | `assets/index-*.js` | 865.17 kB | 230.96 kB | Single monolithic bundle (triggers Vite `> 500 kB` chunk warning); eagerly loads `three`, Globe, Statistics, Forecasts, Timeline, and Stories for every route |
| `css` | `assets/index-*.css` | 26.13 kB | 5.69 kB | Combined stylesheet across all three routes |
| `svg` | `favicon.svg` | 9.30 kB | 1.45 kB | Site icon |
| `svg` | `icons.svg` | 4.91 kB | 2.05 kB | Unused Vite starter template asset (zero references in `src/` or `index.html`) |
| `html` | `index.html` | 0.45 kB | 0.29 kB | Entry document |
| **Total** | **6 files** | **2,484.33 kB** | **1,702.99 kB** | All routes pay the full ~1.70 MB gzip / ~2.48 MB raw payload on initial visit |

### Key Initial Load Bottlenecks
1. **No route-level code splitting**: `frontend/src/App.tsx` statically imports `GlobeRenderer`, `StatisticsDashboard`, and `ForecastsView`. Navigating directly to `#/statistics` or `#/forecasts` downloads the entire Three.js runtime (~550 kB raw) even though neither route mounts WebGL.
2. **Oversized Earth surface texture**: `earth-day.jpg` accounts for **63.5% of total raw bytes** (1.58 MB) and decodes to 5400×2700 RGBA (~58.3 MB VRAM) for a 64×32 sphere rendered at typical desktop/mobile widths.
3. **Zero vendor chunk separation**: Application code and `three`/`react`/`zustand` share one entry hash, invalidating browser cache for the entire 865 kB bundle on every 1-line UI deploy.
4. **Unused static asset**: `public/icons.svg` (4.91 kB) is copied into every production build without any reference.

---

## 2. Globe & Chart Rendering Performance Profile

### Three.js / Globe Rendering Bottlenecks
1. **Per-update GPU geometry/material churn in `StationCollection.updateMarker()`**:
   - Every station allocates its own `SphereGeometry(0.018, 16, 16)` (512 triangles) instead of sharing one geometry across markers.
   - Worse, `updateMarker()` constructs a throwaway `createStationMarker(station)` (allocating a new `SphereGeometry` and `MeshBasicMaterial`), copies `.position`, and immediately calls `.dispose()` on every replay/filter update.
2. **Unconditional arc geometry rebuilds in `createSignalArc.ts` / `SignalArcCollection.ts`**:
   - `updateSignalArc()` unconditionally regenerates a 64-segment great-circle `BufferGeometry` (65 `Vector3` allocations) and disposes the previous GPU buffer on every update even when `source` and `target` coordinates are unchanged.
3. **Unthrottled full-scene raycasting & layout thrashing in `GlobeRenderingContext.ts`**:
   - `handlePointerMove` executes synchronously on every pointer event (up to 120+ Hz), calls `getBoundingClientRect()` (forced synchronous layout), allocates a new `THREE.Vector2`, and raycasts recursively across `this.scene.children` (including the 4,096-triangle Earth sphere, atmosphere, terminator, and solar weather layers) even though only `stations.group` and `signalArcs.group` are interactive.
   - `findObjectForSelection()` traverses the entire Three.js scene graph on selection changes instead of O(1) map lookup.
   - `domElement.style.cursor` is written on every move even when unchanged.
   - The `requestAnimationFrame` loop continues burning GPU/CPU when `document.hidden` is true (background tab).
4. **Reflow inside `ResizeObserver` in `useGlobeRenderer.ts`**:
   - Calls `container.getBoundingClientRect()` inside the `ResizeObserver` callback instead of reading `entry.contentRect`, and recreates camera control closures and `handlePerformanceSnapshot` on every React render.

### Chart Rendering & Re-render Bottlenecks
1. **Unmemoized SVG chart computations on pointer hover (`LineChart`, `BarChart`, `ScatterChart`)**:
   - Moving the pointer calls `setActive(...)`, triggering full recomputation of scales, ticks, sorted points (`[...points].sort(...)` in `ScatterChart`), gap-split segments, and SVG polyline strings on every hover event.
   - `LineChart.onPointerMove` and `ScatterChart.onPointerMove` call `getBoundingClientRect()` synchronously on every move, and `LineChart.nearest` performs a linear O(N) scan over sorted `times`.
2. **Parent section re-computation (`StatisticsDashboard`, `BandSections`, `SolarSection`, `StationSection`)**:
   - Derived arrays (`series`, `totals`, `points`), `Map` instances, and inline `formatTime` closures are recreated on every render, defeating child memoization.

---

## 3. Replay Playback Performance Profile

1. **Buffer array & timestamp parsing churn (`replayBuffer.ts`)**:
   - `mergeReplayObservations()` allocates `[...current, ...incoming]`, re-parses `timestampMicroseconds(observation.observed_at)` with regex + `BigInt` for all up to 500 already-buffered observations on every WebSocket frame, sorts the full buffer, and always returns a fresh array reference.
   - Even when an incoming frame adds zero new observations and no existing observations expire outside the trailing window, a new array reference propagates through `useReplayStore` → `GlobeRenderer` → `filterObservations` → `adaptObservationsForVisualization` → Three.js layer updates.
2. **Per-tick SVG recalculation in `TimelineScrubber.tsx`**:
   - Every 1-second replay tick updates `position`, which recomputes `peakCount = Math.max(...)`, all histogram bucket `<rect>` coordinates via `positionFraction()`, and all event `<line>` coordinates even though only the single cursor `<line>` moved.
3. **Eager secondary panels**:
   - `StoryPanel` (AI explanation drawer) is statically imported into the timeline bundle even though it is only opened on demand when a user inspects an anomaly.

---

## 4. Prioritized Optimization Plan & Target Budgets

| Priority | Bottleneck | Planned Fix | Target Story |
| :---: | --- | --- | --- |
| **P0** | 1.58 MB 5400×2700 Earth texture & unused `icons.svg` | Resize to power-of-two 2048×1024 progressive JPEG (<= 300 kB, ~85% less VRAM) + remove `icons.svg` + long-lived Nginx cache headers | Story 6.2 (`#221`) |
| **P0** | Single 865 kB monolithic JS entry chunk | Configure Vite/Rolldown vendor chunking (`three-vendor`, `react-vendor`) + bundle budget checker (`perf-budgets.json`) | Story 6.2 (`#221`) |
| **P0** | Route-level eager loading of Three.js on Statistics & Forecasts | `React.lazy` + `Suspense` route code splitting + hover/focus preloading + lazy `StoryPanel` | Story 6.4 (`#223`) |
| **P0** | Per-update Three.js geometry/material churn (`StationCollection`, `SignalArcCollection`) | Shared station `SphereGeometry`, in-place coordinate updates, endpoint equality check before arc geometry rebuild, O(1) selection lookup | Story 6.3 (`#222`) |
| **P1** | Unthrottled full-scene raycasting, layout thrashing & background tab burn | rAF-throttled interactive-only raycasting (`stations` + `signalArcs`), cached rect, `entry.contentRect` in `ResizeObserver`, `visibilitychange` loop pause | Story 6.3 (`#222`) |
| **P1** | Chart hover recomputations & replay buffer churn | `React.memo` + `useMemo` on charts & sections, binary-search nearest bucket, timestamp cache & referential stability in `mergeReplayObservations`, memoized timeline density SVG | Story 6.3 (`#222`) |
| **P1** | Automated regression protection | Bundle budget gate in CI, deterministic rendering/replay benchmarks, Playwright load & route-isolation audit, before/after report | Story 6.5 (`#224`) |

### Target Production Budgets (Enforced in Stories 6.2 & 6.5)
- **Initial Entry JS (gzip)**: `<= 30 kB` after route code splitting (down from `230.96 kB` baseline)
- **Non-Globe Route JS (Statistics / Forecasts, gzip)**: `<= 100 kB` (0 bytes of `three`)
- **Total JS across all chunks (gzip)**: `<= 250 kB`
- **CSS total (gzip)**: `<= 10 kB`
- **Earth texture (`earth-day.jpg`, raw)**: `<= 300 kB` (down from `1,578.37 kB` baseline)
- **Total dist payload (raw)**: `<= 1,350 kB` (down from `2,484.33 kB` baseline)
- **Replay 500-observation no-op/incremental merge**: `< 1 ms` p95
- **Globe station/arc update (500 items, unchanged coords)**: `0` GPU geometry rebuilds, `< 2 ms` per update

## 5. Profiling Utilities Included
- `frontend/src/performance/profiler.ts` — Latency percentile summarizer, Navigation/Paint initial-load metrics collector, 60 FPS `FrameBudgetTracker`, `ReplayLatencyRecorder`, and budget evaluator.
- `frontend/scripts/analyze-bundle.mjs` (`npm run perf:bundle`) — Deterministic raw & gzip asset analyzer for `frontend/dist`.
