import { expect, test } from "@playwright/test";
import { globeObservationCount, HISTORY_END, mockBackend, PEAK, timelineTime } from "./helpers/mockBackend";

// Responsiveness on a slow network: each request is delayed, and the UI must
// say what it is waiting for, keep unrelated controls usable, and settle once
// the answer arrives.

const SLOW = 2_500;

test("the globe is usable while the timeline is still loading", async ({ page }) => {
    await mockBackend(page, { timeline: SLOW });
    await page.goto("/");

    await expect(page.getByText("Loading historical activity…")).toBeVisible();
    // Live reports and the globe filters work before the timeline answers.
    await expect(globeObservationCount(page)).toHaveText("3");
    await page.getByLabel("Band").first().selectOption("40m");
    await expect(globeObservationCount(page)).toHaveText("0");
    await page.getByLabel("Band").first().selectOption("");
    await expect(globeObservationCount(page)).toHaveText("3");

    await expect(page.getByRole("button", { name: /Activity peak/ })).toBeVisible({ timeout: SLOW * 2 });
    await expect(page.getByText("Loading historical activity…")).toBeHidden();
});

test("a slow seek says it is setting the time and holds Play until it lands", async ({ page }) => {
    await mockBackend(page, { seek: SLOW });
    await page.goto("/");

    await page.getByRole("button", { name: /Activity peak/ }).click();

    await expect(page.getByText("Setting replay time…")).toBeVisible();
    await expect(page.getByRole("button", { name: "Play" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Return to live" })).toHaveCount(0);

    await expect(page.getByText(`Replay time set to ${timelineTime(PEAK)} UTC`)).toBeVisible({ timeout: SLOW * 2 });
    await expect(page.getByRole("button", { name: "Play" })).toBeEnabled();
});

test("dragging during a slow seek sends only the latest time", async ({ page }) => {
    const backend = await mockBackend(page, { seek: SLOW });
    await page.goto("/");
    const slider = page.getByRole("slider", { name: "Choose a replay time" });
    await expect(slider).toBeVisible();

    await slider.focus();
    for (let press = 0; press < 5; press += 1)
        await page.keyboard.press("ArrowRight");
    await page.keyboard.press("End");

    await expect(page.getByText(/^Replay time set to /)).toBeVisible({ timeout: SLOW * 4 });
    const seeks = backend.controls.filter((control) => control.action === "seek");
    // Rapid key presses are debounced: far fewer requests than presses, ending at the latest.
    expect(seeks.length).toBeLessThanOrEqual(2);
    expect(seeks.at(-1)?.position).toBe(HISTORY_END);
    await expect(slider).toHaveAttribute("aria-valuetext", `${timelineTime(HISTORY_END)} UTC`);
});

test("slow reports before the replay time are announced, and Play works meanwhile", async ({ page }) => {
    const backend = await mockBackend(page, { replayWindow: SLOW });
    await page.goto("/");

    await page.getByRole("button", { name: /Activity peak/ }).click();

    await expect(page.getByText("Loading reports before the selected time…")).toBeVisible();
    await backend.waitForSockets(1);
    await page.getByRole("button", { name: "Play" }).click();
    await expect(page.getByRole("button", { name: "Pause" })).toBeVisible();

    await expect(page.getByText("The globe is showing 2 reports from the 15 minutes before the replay time.")).toBeVisible({ timeout: SLOW * 2 });
    await expect(globeObservationCount(page)).toHaveText("2");
});

test("a dropped stream shows buffering and recovers on reconnect", async ({ page }) => {
    const backend = await mockBackend(page);
    await page.goto("/");
    await page.getByRole("button", { name: /Activity peak/ }).click();
    await backend.waitForSockets(1);
    await page.getByRole("button", { name: "Play" }).click();
    await expect(page.getByRole("button", { name: "Pause" })).toBeVisible();

    await backend.sockets[0].close();

    await expect(page.getByText("Buffering: reconnecting to replay…")).toBeVisible();
    await expect(page.getByRole("button", { name: "Pause" })).toBeDisabled();

    // The page retries after a second; the new stream carries on.
    await backend.waitForSockets(2);
    await expect(page.getByText("Buffering: reconnecting to replay…")).toBeHidden();
    await expect(page.getByRole("button", { name: "Pause" })).toBeEnabled();
});

test("slow play and pause requests lock the controls until the server answers", async ({ page }) => {
    const backend = await mockBackend(page, { control: SLOW });
    await page.goto("/");
    await page.getByRole("button", { name: /Activity peak/ }).click();
    await backend.waitForSockets(1);

    await page.getByRole("button", { name: "Play" }).click();

    await expect(page.getByRole("button", { name: "Play" })).toBeDisabled();
    await expect(page.getByRole("combobox", { name: "Speed" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Pause" })).toBeEnabled({ timeout: SLOW * 2 });
    expect(backend.controls.filter((control) => control.action === "play")).toHaveLength(1);
});

test("the dashboard shows loading states and keeps old charts during a slow refilter", async ({ page }) => {
    await mockBackend(page, { statistics: SLOW });
    await page.goto("/#/statistics");

    const busiest = page.getByRole("region", { name: "Busiest bands" });
    await expect(busiest.getByRole("status")).toContainText("Loading…");
    // Filters are usable before any data arrives.
    await expect(page.locator("#dashboard-band")).toBeEnabled();

    await expect(busiest.getByRole("img", { name: "20m: 60" })).toBeVisible({ timeout: SLOW * 2 });

    await page.locator("#dashboard-band").selectOption("10m");

    // The previous chart stays, marked busy, until the new answer arrives.
    await expect(busiest).toHaveAttribute("aria-busy", "true");
    await expect(busiest.getByRole("img", { name: "20m: 60" })).toBeVisible();
    await expect(busiest.getByRole("img", { name: "10m: 10" })).toBeVisible({ timeout: SLOW * 2 });
    await expect(busiest).toHaveAttribute("aria-busy", "false");
});
