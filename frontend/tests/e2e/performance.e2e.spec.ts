import { expect, test } from "@playwright/test";
import { mockBackend } from "./helpers/mockBackend";

/**
 * Browser performance and code-splitting audit (Story 6.5, #224).
 *
 * Verifies:
 * 1. Non-globe routes (Statistics, Forecasts) never load Three.js, GlobeRenderer,
 *    or the Earth surface texture.
 * 2. Cumulative Layout Shift stays <= 0.1 and First Contentful Paint stays responsive.
 * 3. Globe route loads the optimized <= 300 kB power-of-two Earth texture and defers
 *    StoryPanel until explicitly requested.
 */

const FORECASTS_RESPONSE = {
    forecasts: [],
    unavailable: [],
};

test.describe("frontend performance & code-splitting audit", () => {
    test("Statistics route isolates Three.js and Earth textures with low CLS", async ({ page }) => {
        await mockBackend(page);
        const requestedUrls: string[] = [];
        page.on("request", (req) => requestedUrls.push(req.url()));

        await page.addInitScript(() => {
            (window as unknown as { __cls?: number }).__cls = 0;
            new PerformanceObserver((list) => {
                for (const entry of list.getEntries() as unknown as { value?: number; hadRecentInput?: boolean }[]) {
                    if (!entry.hadRecentInput && typeof entry.value === "number") {
                        (window as unknown as { __cls: number }).__cls += entry.value;
                    }
                }
            }).observe({ type: "layout-shift", buffered: true });
        });

        await page.goto("/#/statistics");
        await expect(page.getByRole("heading", { level: 1, name: "Statistics" })).toBeVisible();

        const metrics = await page.evaluate(() => {
            const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
            const fcp = performance.getEntriesByType("paint").find((e) => e.name === "first-contentful-paint");
            return {
                domContentLoadedMs: nav ? nav.domContentLoadedEventEnd - nav.startTime : null,
                fcpMs: fcp ? fcp.startTime : null,
                cls: (window as unknown as { __cls?: number }).__cls ?? 0,
            };
        });

        expect(metrics.cls).toBeLessThanOrEqual(0.1);
        if (metrics.fcpMs !== null) {
            expect(metrics.fcpMs).toBeLessThan(5000);
        }

        const leakedHeavyAssets = requestedUrls.filter((url) =>
            /three|GlobeRenderer|earth-day\.jpg|StoryPanel/i.test(url),
        );
        expect(leakedHeavyAssets).toEqual([]);
    });

    test("Forecasts route isolates Three.js and Earth textures", async ({ page }) => {
        await mockBackend(page);
        await page.route("**/api/v1/forecasts**", (route) =>
            route.fulfill({
                status: 200,
                contentType: "application/json",
                body: JSON.stringify(FORECASTS_RESPONSE),
            }),
        );

        const requestedUrls: string[] = [];
        page.on("request", (req) => requestedUrls.push(req.url()));

        await page.goto("/#/forecasts");
        await expect(page.getByRole("heading", { level: 1, name: "Forecasts" })).toBeVisible();

        const leakedHeavyAssets = requestedUrls.filter((url) =>
            /three|GlobeRenderer|earth-day\.jpg|StoryPanel/i.test(url),
        );
        expect(leakedHeavyAssets).toEqual([]);
    });

    test("Globe route loads optimized Earth texture (<= 300 kB) and defers StoryPanel", async ({ page }) => {
        await mockBackend(page);
        const requestedUrls: string[] = [];
        let earthTextureBytes: number | null = null;

        page.on("request", (req) => requestedUrls.push(req.url()));
        page.on("response", async (res) => {
            if (res.url().includes("/textures/earth/earth-day.jpg")) {
                const body = await res.body();
                earthTextureBytes = body.byteLength;
            }
        });

        await page.goto("/");
        await expect(page.locator(".globe-container canvas")).toBeVisible();
        await expect.poll(() => earthTextureBytes, { timeout: 10_000 }).not.toBeNull();

        expect(earthTextureBytes!).toBeLessThanOrEqual(300 * 1024);

        const eagerlyLoadedStory = requestedUrls.filter((url) => /StoryPanel/i.test(url));
        expect(eagerlyLoadedStory).toEqual([]);
    });
});
