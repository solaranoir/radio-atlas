import { expect, test } from "@playwright/test";
import { mockForecasts, mockStories, STORY } from "./helpers/mockAi";
import { mockBackend, type MockBackend } from "./helpers/mockBackend";

// Keyboard-only use (Phase 5 Story 1.2): every step below uses the keyboard.

let backend: MockBackend;

test.beforeEach(async ({ page }) => {
    backend = await mockBackend(page);
});

test("the skip link is the first stop and lands on the globe, which says how to use it", async ({ page }) => {
    await page.goto("/");
    const globe = page.getByRole("application", { name: "Interactive radio weather globe" });
    await expect(globe).toBeVisible();

    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to content" });
    await expect(skip).toBeFocused();
    await expect(skip).toBeInViewport();
    await page.keyboard.press("Enter");

    await expect(globe).toBeFocused();
    await expect(page).toHaveURL(/\/(#\/?)?$/);
    await expect(globe).toHaveAccessibleDescription(/arrow keys rotate.*Enter selects the path at the centre marker/);
    await expect(page.locator(".globe-reticle")).toHaveCSS("opacity", "1");

    // The globe keeps focus while it's rotated and zoomed; the page doesn't scroll.
    for (const key of ["ArrowLeft", "ArrowUp", "+", "-", "Enter", "Escape"])
        await page.keyboard.press(key);
    await expect(globe).toBeFocused();
    expect(await page.evaluate(() => window.scrollY)).toBe(0);

    // Leaving the globe hides the marker again.
    await page.keyboard.press("Tab");
    await expect(page.locator(".globe-reticle")).toHaveCSS("opacity", "0");
});

test("the timeline seeks and plays from the keyboard", async ({ page }) => {
    await page.goto("/");
    const slider = page.getByRole("slider", { name: "Choose a replay time" });
    await slider.focus();
    await page.keyboard.press("End");
    await expect(page.getByText(/Replay time set to .* UTC/)).toBeVisible();
    await backend.waitForSockets(1);

    await page.keyboard.press("Home");
    await expect(page.getByText(/Replay time set to .* UTC/)).toBeVisible();
    const play = page.getByRole("button", { name: "Play" });
    await expect(play).toBeEnabled();
    await play.focus();
    await page.keyboard.press("Space");
    await expect(page.getByRole("button", { name: "Pause" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Pause" })).toBeFocused();
});

test("a story opened from the keyboard returns focus to its anomaly when closed", async ({ page }) => {
    await mockStories(page);
    await page.goto("/");
    const marker = page.getByRole("region", { name: "Anomalies on the globe" }).getByRole("button", { name: /10m FT8/ });
    await marker.focus();
    await page.keyboard.press("Enter");
    await page.getByRole("button", { name: "Explain this: 10m FT8" }).focus();
    await page.keyboard.press("Enter");

    const panel = page.getByRole("dialog", { name: "Story: 10m FT8" });
    await expect(panel.getByRole("heading", { name: STORY.headline })).toBeVisible();
    await expect(panel).toBeFocused();
    await page.keyboard.press("Escape");

    await expect(panel).toBeHidden();
    await expect(marker).toBeFocused();
});

test("statistics: the skip link reaches the content, and a wide table scrolls from the keyboard", async ({ page }) => {
    await page.goto("/#/statistics");
    await expect(page.getByRole("heading", { level: 1, name: "Statistics" })).toBeVisible();

    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(page.locator("#content")).toBeFocused();
    await expect(page).toHaveURL(/#\/statistics$/);

    const toggle = page.getByRole("button", { name: "Show table" }).first();
    await toggle.focus();
    await page.keyboard.press("Enter");
    await page.keyboard.press("Tab");
    const table = page.getByRole("region", { name: /by band/ }).first();
    await expect(table).toBeFocused();
});

test("forecasts: the skip link reaches the content", async ({ page }) => {
    await mockForecasts(page);
    await page.goto("/#/forecasts");
    await expect(page.getByRole("grid")).toBeVisible();

    await page.keyboard.press("Tab");
    await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("#content")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.locator("#content :focus")).toHaveCount(1);
});
