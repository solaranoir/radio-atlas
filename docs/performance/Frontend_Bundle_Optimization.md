# Frontend Bundle & Static Asset Optimization (Phase 5 Story 6.2)

> Tracking issues: `#221` (Story 6.2) and `#219` (Phase 5 Epic 6: Frontend Performance Optimization).

## Summary of Changes

1. **Earth Surface Texture Optimization (`frontend/public/textures/earth/earth-day.jpg`)**:
   - Resized from `5400×2700` baseline JPEG (`1,578.37 kB` raw / ~58.3 MB uncompressed RGBA GPU VRAM) to a WebGL power-of-two `2048×1024` progressive optimized JPEG (`198.56 kB` raw / ~8.4 MB VRAM).
   - Cuts transfer size by **87.4%** and GPU texture memory by **85.6%** while remaining within `MAX_TEXTURE_SIZE = 4096` on mobile and integrated GPUs.
2. **Removed Unused Static Asset**:
   - Deleted unused Vite scaffold asset `frontend/public/icons.svg` (`4.91 kB`, zero references in `src/` or `index.html`).
3. **Vite 8 / Rolldown Vendor Chunking & Tree-Shaking (`frontend/vite.config.ts`)**:
   - Split `three` into an independently cached `three-vendor` chunk and `react` / `react-dom` / `scheduler` / `zustand` into `react-vendor` using Rolldown `codeSplitting.groups`, targeting `es2022` with `cssCodeSplit: true`.
   - Removed the unnecessary Three.js namespace import from pure coordinate math (`geographicCoordinates.ts`) and switched `greatCirclePath.ts` and `createRaycaster.ts` to explicit named imports.
4. **Static Asset Caching (`frontend/nginx.conf`, `frontend/nginx.prod.conf`)**:
   - Added a dedicated `location /textures/` block with 30-day `Cache-Control: public, max-age=2592000` alongside immutable 1-year caching for hashed `/assets/` and gzip compression for JS/CSS/JSON/SVG.
5. **Automated Budget Enforcement (`frontend/perf-budgets.json`, `npm run perf:check`)**:
   - Extended `frontend/scripts/analyze-bundle.mjs` with `--check` to assert raw and gzip size budgets on every build.

## Before vs. After (Story 6.2)

| Metric | Story 6.1 Baseline | Story 6.2 Optimized | Delta |
| --- | ---: | ---: | ---: |
| Entry JS (`index-*.js`, raw) | 865.17 kB | 138.63 kB | **-84.0%** |
| Entry JS (`index-*.js`, gzip) | 230.96 kB | 40.08 kB | **-82.6%** |
| Earth texture (`earth-day.jpg`, raw) | 1,578.37 kB | 198.56 kB | **-87.4%** |
| Earth texture VRAM (uncompressed RGBA) | 58.32 MB | 8.39 MB | **-85.6%** |
| Total `dist/` payload (raw) | 2,484.33 kB | 1,099.88 kB | **-55.7%** |
| Total `dist/` payload (gzip) | 1,702.99 kB | 429.86 kB | **-74.8%** |

*(Route-based lazy loading in Story 6.4 will further cut entry JS below 10 kB gzip and prevent non-globe routes from downloading `three-vendor`.)*
