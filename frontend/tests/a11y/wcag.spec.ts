import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { mockForecasts, mockStories, STORY } from "../e2e/helpers/mockAi";
import { mockBackend } from "../e2e/helpers/mockBackend";

/**
 * Automated WCAG 2.2 A/AA conformance (Phase 5 Stories 1.1 and 1.5).
 *
 * Scans every view and the main interactive states with axe-core and fails
 * on any violation. Each state's results are also written to
 * test-results/a11y/<state>.json, with the checks axe couldn't decide
 * ("incomplete"), for review. See docs/accessibility/Accessibility_Conformance.md.
 */

const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
const OUT = "test-results/a11y";

async function scan(page: Page, state: string): Promise<void> {
    const results = await new AxeBuilder({ page }).withTags(WCAG).analyze();
    const violations = results.violations.map((v) => ({
        id: v.id,
        impact: v.impact,
        help: v.help,
        tags: v.tags.filter((tag) => tag.startsWith("wcag")),
        nodes: v.nodes.map((n) => ({ target: n.target.join(" "), summary: n.failureSummary })),
    }));
    // Checks axe couldn't decide (often contrast over gradients or canvas): reviewed by hand.
    const incomplete = results.incomplete.map((v) => ({ id: v.id, help: v.help, nodes: v.nodes.map((n) => n.target.join(" ")) }));
    mkdirSync(OUT, { recursive: true });
    writeFileSync(`${OUT}/${state}.json`, JSON.stringify({ state, url: page.url(), violations, incomplete }, null, 2));
    test.info().annotations.push({ type: "violations", description: `${state}: ${violations.map((v) => `${v.id}×${v.nodes.length}`).join(", ") || "none"}` });
    expect.soft(violations, `WCAG violations in ${state}`).toEqual([]);
}

test.describe("WCAG conformance", () => {
    test("globe, timeline and replay", async ({ page }) => {
        await mockBackend(page);
        await page.goto("/");
        await expect(page.getByRole("application", { name: "Interactive radio weather globe" })).toBeVisible();
        await scan(page, "globe-live");

        await page.getByRole("button", { name: /Activity peak/ }).click();
        await expect(page.getByText(/Replay time set to/)).toBeVisible();
        await scan(page, "globe-replay");

        await page.getByRole("button", { name: "Expand timeline" }).click();
        await scan(page, "timeline-expanded");
    });

    test("anomaly popover and story panel", async ({ page }) => {
        await mockBackend(page);
        await mockStories(page);
        await page.goto("/");
        await page.getByRole("region", { name: "Anomalies on the globe" }).getByRole("button", { name: /10m FT8/ }).click();
        await scan(page, "anomaly-popover");

        await page.getByRole("button", { name: "Explain this: 10m FT8" }).click();
        const panel = page.getByRole("dialog", { name: "Story: 10m FT8" });
        await expect(panel.getByRole("heading", { name: STORY.headline })).toBeVisible();
        await scan(page, "story-panel");

        await panel.getByRole("button", { name: "Flag a problem" }).click();
        await scan(page, "story-flag-form");
    });

    test("statistics", async ({ page }) => {
        await mockBackend(page);
        await page.goto("/#/statistics");
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await page.waitForLoadState("networkidle");
        await scan(page, "statistics");

        await page.getByRole("button", { name: "Show table" }).first().click();
        await scan(page, "statistics-table");
    });

    test("forecasts", async ({ page }) => {
        await mockForecasts(page);
        await page.goto("/#/forecasts");
        await expect(page.getByRole("grid")).toBeVisible();
        await scan(page, "forecasts");

        await page.getByRole("button", { name: "Show table" }).first().click();
        await scan(page, "forecasts-table");
    });

    // WCAG 1.4.10 (reflow at 320 CSS px) and 1.4.4 (text at 200%): no view may
    // scroll sideways.
    test("reflow at 320 px and text at 200%", async ({ page }) => {
        await mockBackend(page);
        await mockForecasts(page);
        const results: Record<string, { reflow: number; text200: number }> = {};
        for (const [name, path] of [["globe", "/"], ["statistics", "/#/statistics"], ["forecasts", "/#/forecasts"]] as const) {
            const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
            await page.setViewportSize({ width: 320, height: 800 });
            // A fresh document each time: hash routes don't reload, so the 200% style would stay.
            await page.goto("about:blank");
            await page.goto(path);
            await page.waitForLoadState("networkidle");
            const reflow = await overflow();
            await page.setViewportSize({ width: 1280, height: 800 });
            await page.addStyleTag({ content: "html { font-size: 200% !important; }" });
            await page.waitForTimeout(200);
            results[name] = { reflow, text200: await overflow() };
        }
        mkdirSync(OUT, { recursive: true });
        writeFileSync(`${OUT}/reflow.json`, JSON.stringify(results, null, 2));
        test.info().annotations.push({ type: "overflow", description: JSON.stringify(results) });
        expect(results).toEqual({
            globe: { reflow: 0, text200: 0 },
            statistics: { reflow: 0, text200: 0 },
            forecasts: { reflow: 0, text200: 0 },
        });
    });
});
