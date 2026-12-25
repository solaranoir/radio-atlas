import { expect, type Page, test } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { mockForecasts } from "../e2e/helpers/mockAi";
import { mockBackend } from "../e2e/helpers/mockBackend";

/**
 * Keyboard-only traversal of every view (Phase 5 Story 1.5).
 *
 * Tabs from the top of the page until focus returns to where it started and
 * checks that:
 * - every stop shows a visible focus indicator (WCAG 2.4.7);
 * - every visible, enabled control is reached (2.1.1);
 * - focus never gets stuck (2.1.2: no keyboard trap).
 *
 * The order is written to test-results/a11y/focus-<view>.json.
 */

const MAX_STOPS = 200;

interface Stop {
    name: string;
    indicator: boolean;
}

async function focused(page: Page): Promise<(Stop & { key: string }) | null> {
    return page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null;
        if (!el || el === document.body)
            return null;
        const style = getComputedStyle(el);
        const after = getComputedStyle(el, "::after");
        // A date field's calendar button is a separate stop inside the field; the field shows the ring.
        const outline = style.outlineStyle !== "none" && parseFloat(style.outlineWidth) > 0;
        const shadow = style.boxShadow !== "none";
        // The globe draws its focus ring on ::after; chart rows ring their hit area.
        const ring = after.borderStyle !== "none" && after.borderColor !== "rgba(0, 0, 0, 0)" && parseFloat(after.borderWidth) > 0;
        const child = el.querySelector(".chart__hit");
        const childRing = child ? getComputedStyle(child).stroke !== "none" : false;
        const label = el.getAttribute("aria-label") ?? el.textContent?.trim().slice(0, 60) ?? "";
        if (!el.dataset.a11yKey)
            el.dataset.a11yKey = String(Math.random());
        return {
            key: el.dataset.a11yKey,
            name: `${el.tagName.toLowerCase()}${el.getAttribute("role") ? `[role=${el.getAttribute("role")}]` : ""} "${label}"`,
            indicator: outline || shadow || ring || childRing,
        };
    });
}

async function unreached(page: Page): Promise<string[]> {
    return page.evaluate(() => {
        const selector = "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])";
        return [...document.querySelectorAll<HTMLElement>(selector)]
            .filter((el) => !el.dataset.a11yKey && el.offsetParent !== null && getComputedStyle(el).visibility !== "hidden" && !el.closest("[inert], [aria-hidden=true]"))
            // Only one radio in a group is a Tab stop; the arrow keys move within it.
            .filter((el) => !(el instanceof HTMLInputElement && el.type === "radio" && !el.checked))
            .map((el) => `${el.tagName.toLowerCase()} "${el.getAttribute("aria-label") ?? el.textContent?.trim().slice(0, 60) ?? ""}"`);
    });
}

async function traverse(page: Page, view: string): Promise<void> {
    await page.locator("body").focus();
    const stops: Stop[] = [];
    let first: string | null = null;
    for (let n = 0; n < MAX_STOPS; n += 1) {
        await page.keyboard.press("Tab");
        const stop = await focused(page);
        if (!stop)
            continue; // Passing through the browser chrome.
        if (stop.key === first)
            break; // Back at the start: the whole page has been visited.
        first ??= stop.key;
        stops.push({ name: stop.name, indicator: stop.indicator });
    }
    mkdirSync("test-results/a11y", { recursive: true });
    writeFileSync(`test-results/a11y/focus-${view}.json`, JSON.stringify(stops, null, 2));

    expect(stops.length, "the page has Tab stops").toBeGreaterThan(3);
    expect(stops.length, "focus came back to the start (no keyboard trap)").toBeLessThan(MAX_STOPS);
    expect(stops[0].name, "the skip link is the first stop").toContain("Skip to content");
    expect(stops.filter((stop) => !stop.indicator).map((stop) => stop.name), "stops without a visible focus indicator").toEqual([]);
    expect(await unreached(page), "controls never reached by Tab").toEqual([]);
}

test.beforeEach(async ({ page }) => {
    await mockBackend(page);
    await mockForecasts(page);
});

test("globe: every control is reachable by Tab, with a visible focus indicator", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("application", { name: "Interactive radio weather globe" })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await traverse(page, "globe");
});

test("statistics: every control is reachable by Tab, with a visible focus indicator", async ({ page }) => {
    await page.goto("/#/statistics");
    await expect(page.getByRole("heading", { level: 1, name: "Statistics" })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await traverse(page, "statistics");
});

test("forecasts: every control is reachable by Tab, with a visible focus indicator", async ({ page }) => {
    await page.goto("/#/forecasts");
    await expect(page.getByRole("grid")).toBeVisible();
    await page.waitForLoadState("networkidle");
    await traverse(page, "forecasts");
});
