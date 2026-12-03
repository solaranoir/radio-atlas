import { expect, test } from "@playwright/test";
import { globeObservationCount, mockBackend, observation, PEAK, shift, timelineTime, type MockBackend } from "./helpers/mockBackend";

// Replay-to-globe synchronization: the timeline's replay session drives what
// the globe draws, frame by frame, and the globe returns to live afterwards.

let backend: MockBackend;

test.beforeEach(async ({ page }) => {
    backend = await mockBackend(page);
    await page.goto("/");
    await expect(page.getByRole("application", { name: "Interactive radio weather globe" })).toBeVisible();
    await expect(globeObservationCount(page)).toHaveText("3");
});

async function seekToPeak(page: import("@playwright/test").Page) {
    await page.getByRole("button", { name: /Activity peak/ }).click();
    await expect(page.getByText(`Replay time set to ${timelineTime(PEAK)} UTC`)).toBeVisible();
    await backend.waitForSockets(1);
}

test("a seek shows the reports from just before that time on the globe", async ({ page }) => {
    await seekToPeak(page);

    expect(backend.controls).toContainEqual({ action: "seek", position: PEAK });
    await expect(globeObservationCount(page)).toHaveText("2");
    await expect(page.getByText("The globe is showing 2 reports from the 15 minutes before the replay time.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Play" })).toBeEnabled();
});

test("playing streams reports onto the globe and moves the timeline with them", async ({ page }) => {
    await seekToPeak(page);

    await page.getByRole("button", { name: "Play" }).click();
    await expect(page.getByRole("button", { name: "Pause" })).toBeVisible();
    expect(backend.controls.at(-1)).toEqual({ action: "play" });

    const first = shift(PEAK, 1);
    backend.sendFrame({ position: first, observations: [observation(201, shift(PEAK, 0.5)), observation(202, first)] });

    await expect(page.getByText(`Playing ${timelineTime(first)} UTC`)).toBeVisible();
    await expect(globeObservationCount(page)).toHaveText("4");
    await expect(page.getByRole("slider", { name: "Choose a replay time" })).toHaveAttribute("aria-valuetext", `${timelineTime(first)} UTC`);

    // Twenty minutes on, every report so far is older than the 15-minute replay window.
    const later = shift(PEAK, 20);
    backend.sendFrame({ position: later, observations: [observation(203, shift(later, -1))] });

    await expect(page.getByText(`Playing ${timelineTime(later)} UTC`)).toBeVisible();
    await expect(globeObservationCount(page)).toHaveText("1");
});

test("the globe filters apply to replayed reports", async ({ page }) => {
    await seekToPeak(page);
    await page.getByRole("button", { name: "Play" }).click();
    const at = shift(PEAK, 1);
    backend.sendFrame({ position: at, observations: [observation(301, at, "10m")] });
    await expect(globeObservationCount(page)).toHaveText("3");

    await page.getByLabel("Band").first().selectOption("10m");

    await expect(globeObservationCount(page)).toHaveText("1");
});

test("pause stops the clock and the speed control reaches the server", async ({ page }) => {
    await seekToPeak(page);
    await page.getByRole("button", { name: "Play" }).click();
    await page.getByRole("button", { name: "Pause" }).click();
    await expect(page.getByRole("button", { name: "Play" })).toBeVisible();
    expect(backend.controls.at(-1)).toEqual({ action: "pause" });

    await page.getByRole("combobox", { name: "Speed" }).selectOption({ label: "1 hour / second" });

    await expect.poll(() => backend.controls.at(-1)).toEqual({ action: "speed", speed: 3600 });
    await expect(page.getByRole("combobox", { name: "Speed" })).toHaveValue("3600");
});

test("the end of history disables Play until a new time is chosen", async ({ page }) => {
    await seekToPeak(page);
    await page.getByRole("button", { name: "Play" }).click();

    backend.sendFrame({ position: shift(PEAK, 60), state: "completed" });

    await expect(page.getByText(/· end of history$/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Play" })).toBeDisabled();

    await page.getByRole("button", { name: "Beginning" }).click();
    await expect(page.getByRole("button", { name: "Play" })).toBeEnabled();
});

test("Return to live puts the live reports back on the globe", async ({ page }) => {
    await seekToPeak(page);
    await expect(globeObservationCount(page)).toHaveText("2");

    await page.getByRole("button", { name: "Return to live" }).click();

    await expect(globeObservationCount(page)).toHaveText("3");
    await expect(page.getByText(/The globe shows live activity/)).toBeVisible();
    await expect(page.getByText("Choose a time to enable Play.")).toBeVisible();
});
