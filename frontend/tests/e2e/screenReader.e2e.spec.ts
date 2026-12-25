import { expect, test } from "@playwright/test";
import { mockForecasts } from "./helpers/mockAi";
import { mockBackend, observation, PEAK, shift, timelineTime, type MockBackend } from "./helpers/mockBackend";

// Screen reader support (Phase 5 Story 1.3): titles, the globe's text
// alternative, and replay announcements that don't repeat every frame.

let backend: MockBackend;

test.beforeEach(async ({ page }) => {
    backend = await mockBackend(page);
});

test("each view has its own page title", async ({ page }) => {
    await mockForecasts(page);
    await page.goto("/");
    await expect(page).toHaveTitle("Globe · Radio Atlas");
    await page.getByRole("link", { name: "Statistics" }).click();
    await expect(page).toHaveTitle("Statistics · Radio Atlas");
    await page.getByRole("link", { name: "Forecasts" }).click();
    await expect(page).toHaveTitle("Forecasts · Radio Atlas");
});

test("the globe's reports are available as a table", async ({ page }) => {
    await page.goto("/");
    const toggle = page.getByRole("button", { name: "Show reports as a table (3)" });
    await toggle.click();

    await expect(page.getByRole("button", { name: "Hide reports table" })).toHaveAttribute("aria-expanded", "true");
    const table = page.getByRole("table", { name: "3 reports on the globe, newest first" });
    await expect(table.getByRole("row")).toHaveCount(4);
    await expect(table.getByRole("columnheader")).toHaveText(["Time (UTC)", "Band", "Heard from", "Heard by", "SNR (dB)"]);
});

test("replay announces changes of state, not every frame", async ({ page }) => {
    await page.goto("/");
    const announcer = page.locator(".timeline .visually-hidden[role=status]");

    await page.getByRole("button", { name: /Activity peak/ }).click();
    await expect(announcer).toHaveText(`Ready to play from ${timelineTime(PEAK)} UTC.`);
    await backend.waitForSockets(1);

    await page.getByRole("button", { name: "Play" }).click();
    await expect(announcer).toHaveText(/^Playing at /);
    const playing = await announcer.textContent();

    for (const minutes of [1, 2, 3]) {
        const position = shift(PEAK, minutes);
        backend.sendFrame({ position, observations: [observation(300 + minutes, position)] });
        await expect(page.getByText(`Playing ${timelineTime(position)} UTC`)).toBeVisible();
        await expect(announcer).toHaveText(playing ?? "");
    }

    await page.getByRole("button", { name: "Pause" }).click();
    await expect(announcer).toHaveText(/^Ready to play from /);
});
