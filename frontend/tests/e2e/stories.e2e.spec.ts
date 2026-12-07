import { expect, test } from "@playwright/test";
import { mockStories, STORY } from "./helpers/mockAi";
import { mockBackend, PEAK, type MockBackend } from "./helpers/mockBackend";

let backend: MockBackend;

test.beforeEach(async ({ page }) => {
    backend = await mockBackend(page);
});

test("a story's citations lead to their evidence, and flags reach the API", async ({ page }) => {
    const calls = await mockStories(page);
    await page.goto("/");

    await page.getByRole("region", { name: "Anomalies on the globe" }).getByRole("button", { name: /10m FT8/ }).click();
    await page.getByRole("button", { name: "Explain this: 10m FT8" }).click();

    const panel = page.getByRole("dialog", { name: "Story: 10m FT8" });
    await expect(panel.getByRole("heading", { name: STORY.headline })).toBeVisible();
    // The dev server's StrictMode may send (and abort) the first request twice.
    expect(new Set(calls.requests.map((body) => JSON.stringify(body)))).toEqual(new Set([JSON.stringify({ anomaly_id: "a1", regenerate: false })]));
    await expect(panel.getByRole("article", { name: "Written by AI" })).toContainText("Medium confidence");

    await panel.getByRole("button", { name: "Evidence 2: Solar flux was 182 on Nov 29." }).first().click();
    const item = panel.locator("li.story-evidence__item.is-open");
    await expect(item).toBeFocused();
    await expect(item).toContainText("solar flux: 182 sfu");
    await expect(item).toContainText("The raw reports for this time have aged out");

    await panel.getByRole("button", { name: "Flag a problem" }).click();
    await panel.getByLabel("What's the problem?").selectOption("wrong");
    await panel.getByLabel("Details (optional)").fill("Flux was 120 that day.");
    await panel.getByRole("button", { name: "Send" }).click();
    await expect(panel.getByText("Thanks. Someone will review this story.")).toBeVisible();
    expect(calls.flags).toEqual([{ category: "wrong", comment: "Flux was 120 that day." }]);

    await page.keyboard.press("Escape");
    await expect(panel).toBeHidden();
});

test("evidence from the timeline moves replay to its time", async ({ page }) => {
    await mockStories(page);
    await page.goto("/");

    await page.getByLabel("Anomalies by time").getByRole("button").first().click();
    await page.getByRole("button", { name: "Explain this: 10m FT8" }).click();
    const panel = page.getByRole("dialog", { name: "Story: 10m FT8" });
    await panel.getByRole("button", { name: /^1\s*10m FT8 had 2,410 reports/ }).click();
    await panel.getByRole("button", { name: "Replay from 2026-11-29 01:00 UTC" }).click();
    await expect.poll(() => backend.controls).toContainEqual({ action: "seek", position: PEAK });
});

test("a story that can't be had says why and offers a retry", async ({ page }) => {
    const calls = await mockStories(page, { status: 503 });
    await page.goto("/");
    await page.getByRole("region", { name: "Anomalies on the globe" }).getByRole("button", { name: /10m FT8/ }).click();
    await page.getByRole("button", { name: "Explain this: 10m FT8" }).click();
    const panel = page.getByRole("dialog", { name: "Story: 10m FT8" });
    await expect(panel.getByRole("alert")).toContainText("Stories aren't switched on here yet.");
    const before = calls.requests.length;
    await panel.getByRole("button", { name: "Retry" }).click();
    await expect.poll(() => calls.requests.length).toBe(before + 1);
});
