# Frontend Rendering Performance Optimizations (Phase 5 Story 6.3)

> Tracking issues: `#222` (Story 6.3) and `#219` (Phase 5 Epic 6: Frontend Performance Optimization).

## 1. Three.js Globe Rendering Paths
- **Shared Station Geometry (`createStationMarker.ts`, `StationCollection.ts`)**: All station markers share a single `SphereGeometry` owned by `StationCollection` instead of allocating one 512-triangle sphere per station. `updateMarker()` updates positions in place (skipping coordinate recomputation when latitude/longitude are unchanged) and no longer allocates/disposes throwaway meshes on every replay frame.
- **Arc Geometry Reuse (`createSignalArc.ts`, `SignalArcCollection.ts`)**: `updateSignalArc()` compares `source` and `target` coordinates before rebuilding `BufferGeometry`, turning metadata/strength updates into O(1) operations with zero GPU buffer churn.
- **Scoped Interactive Raycasting & rAF Throttling (`GlobeRenderingContext.ts`)**:
  - Raycasting targets only visible interactive groups (`stations.group`, `signalArcs.group`), skipping Earth (4,096 triangles), atmosphere, terminator, solar weather, spot density, and anomaly layers.
  - `pointermove` events are coalesced to at most one raycast per animation frame (`requestAnimationFrame`) using a pre-allocated `Vector2` and cached canvas `DOMRect` (eliminating forced layout reflows on every mouse move).
  - Cursor CSS writes are guarded so `domElement.style.cursor` only mutates on state transitions.
  - `findObjectForSelection()` uses O(1) `stations.getMarker(id)` and `signalArcs.getArc(id)` lookups instead of full `scene.traverse()`.
  - The WebGL render loop automatically pauses when `document.hidden` is true (`visibilitychange`) and skips `update()` calls for hidden layers.
- **Reflow-Free ResizeObserver (`useGlobeRenderer.ts`, `GlobeRenderer.tsx`)**: Reads `entry.contentRect` instead of calling `getBoundingClientRect()`, memoizes camera control callbacks, keeps `onSelectionChange` in a ref so WebGL context is never torn down on handler updates, and hoists the dev performance snapshot handler to module scope.

## 2. Chart Re-render & Layout Thrashing Optimizations
- **`LineChart`, `BarChart`, `ScatterChart`**: Wrapped in `React.memo`; scales, ticks, sorted points, gap-split segments, and SVG path/polyline strings are memoized via `useMemo` so pointer hover only re-renders the crosshair/tooltip overlay.
- **Layout & Lookup Improvements**: `LineChart` uses O(log N) binary search for nearest time buckets; `LineChart` and `ScatterChart` cache SVG bounding rects on `pointerenter` to eliminate `getBoundingClientRect()` reflows on every pointer move; `useElementWidth` guards against no-op width updates.
- **Stable Parent Props (`StatisticsDashboard`, `BandSections`, `SolarSection`, `StationSection`)**: Memoized derived series, bar rows, maps, and `formatTime` callbacks so parent renders preserve child chart memoization.

## 3. Replay Frame Handling & Timeline Rendering
- **Zero-Churn Replay Buffer (`replayBuffer.ts`)**: Caches parsed microsecond timestamps in a `WeakMap<RadioObservation, bigint | null>`, avoids `[...current, ...incoming]` spread allocations, and preserves `current` array identity when an incoming frame is empty and no buffered entries expire—preventing unnecessary React + Three.js updates on quiet replay ticks.
- **Memoized Timeline Histogram (`TimelineScrubber.tsx`)**: Memoizes `peakCount`, static density `<rect>` bars, and event `<line>` markers on `[data, rangeStart, rangeEnd]` so 1-second replay ticks only reposition the single cursor `<line>`.
