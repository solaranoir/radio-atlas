import { expect, test } from "@playwright/test";
import { mockForecasts } from "./helpers/mockAi";
import { mockBackend } from "./helpers/mockBackend";

// Visual accessibility (Phase 5 Story 1.4).

test.beforeEach(async ({ page }) => {
    await mockBackend(page);
    await mockForecasts(page);
});

test("the system's reduced-motion preference reaches every view", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/#/statistics");
    await expect(page.locator("html")).toHaveAttribute("data-motion", "reduced");
    const duration = await page.getByRole("link", { name: "Globe" }).evaluate((el) => getComputedStyle(el).transitionDuration);
    expect(duration.split(",").every((d) => parseFloat(d) <= 0.00001)).toBe(true);
});

test("the Animation setting overrides the system and is remembered", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator("html")).toHaveAttribute("data-motion", "full");
    await page.getByRole("radio", { name: "Reduce motion" }).check();
    await expect(page.locator("html")).toHaveAttribute("data-motion", "reduced");

    await page.goto("/#/forecasts");
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-motion", "reduced");
});

test("form fields have a 3:1 boundary", async ({ page }) => {
    await page.goto("/#/forecasts");
    const field = page.getByRole("textbox", { name: /Station/ });
    await expect(field).toHaveCSS("border-top-color", "rgb(95, 123, 150)");
});

for (const [name, path] of [["globe", "/"], ["statistics", "/#/statistics"], ["forecasts", "/#/forecasts"]] as const) {
    test(`${name} reflows at 320 px without horizontal scrolling`, async ({ page }) => {
        await page.setViewportSize({ width: 320, height: 800 });
        await page.goto(path);
        await page.waitForLoadState("networkidle");
        expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
    });
}
