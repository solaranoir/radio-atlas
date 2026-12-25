import { expect, type Page, test } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { mockForecasts } from "../e2e/helpers/mockAi";
import { mockBackend } from "../e2e/helpers/mockBackend";

/**
 * What screen reader users navigate by (Phase 5 Story 1.5): landmarks, one
 * h1 per view, headings that never skip a level, and named regions.
 *
 * This is not a substitute for a real screen reader: the manual checklist in
 * docs/accessibility/Accessibility_Conformance.md covers that. Each view's
 * accessibility tree, which is what a screen reader reads from, is written to
 * test-results/a11y/tree-<view>.yml for review.
 */

async function headingLevels(page: Page): Promise<{ level: number; name: string }[]> {
    return page.evaluate(() => [...document.querySelectorAll<HTMLElement>("h1, h2, h3, h4, h5, h6")]
        .filter((el) => !el.closest("[aria-hidden=true], [hidden]"))
        .map((el) => ({ level: Number(el.tagName[1]), name: el.textContent?.trim() ?? "" })));
}

async function checkStructure(page: Page, view: string, h1: string): Promise<void> {
    mkdirSync("test-results/a11y", { recursive: true });
    writeFileSync(`test-results/a11y/tree-${view}.yml`, await page.locator("body").ariaSnapshot());

    await expect(page.getByRole("main")).toHaveCount(1);
    await expect(page.getByRole("navigation", { name: "Views" })).toHaveCount(1);
    await expect(page.getByRole("link", { name: "Skip to content" })).toHaveCount(1);

    const headings = await headingLevels(page);
    expect(headings.filter((h) => h.level === 1).map((h) => h.name), "exactly one h1").toEqual([h1]);
    expect(headings[0], "the h1 comes first").toEqual({ level: 1, name: h1 });
    const skips = headings.slice(1).filter((h, i) => h.level > headings[i].level + 1);
    expect(skips, "headings that skip a level").toEqual([]);
}

test.beforeEach(async ({ page }) => {
    await mockBackend(page);
    await mockForecasts(page);
});

test("globe: landmarks, headings and the globe's text alternative", async ({ page }) => {
    await page.goto("/");
    await page.waitForLoadState("networkidle");
    await checkStructure(page, "globe", "Globe");

    await expect(page.getByRole("complementary", { name: "Globe controls" })).toBeVisible();
    await expect(page.getByRole("application", { name: "Interactive radio weather globe" })).toHaveAccessibleDescription(/arrow keys/i);
    await expect(page.getByRole("button", { name: /^Show reports as a table/ })).toBeVisible();
    await expect(page.getByRole("group", { name: "Replay controls" })).toBeVisible();
});

test("statistics: landmarks, headings and named charts", async ({ page }) => {
    await page.goto("/#/statistics");
    await page.waitForLoadState("networkidle");
    await checkStructure(page, "statistics", "Statistics");

    await expect(page.getByRole("group", { name: "Dashboard filters" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Busiest bands" })).toBeVisible();
});

test("forecasts: landmarks, headings and named charts", async ({ page }) => {
    await page.goto("/#/forecasts");
    await page.waitForLoadState("networkidle");
    await checkStructure(page, "forecasts", "Forecasts");

    await expect(page.getByRole("group", { name: "Forecast controls" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Chance of opening, by band and hour" })).toBeVisible();
});
