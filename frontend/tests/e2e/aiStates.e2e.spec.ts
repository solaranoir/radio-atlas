import { expect, test } from "@playwright/test";
import { mockForecasts, mockStories, STORY } from "./helpers/mockAi";
import { globeObservationCount, mockBackend } from "./helpers/mockBackend";

// Loading and error states of the AI-backed views (Phase 4 Story 8.4): each
// says what it is waiting for, keeps the rest of the page usable, keeps old
// results while reloading, and explains failures with a way to retry.

const SLOW = 2_500;

test("forecasts say they're loading, keep controls usable, and keep the old grid while reloading", async ({ page }) => {
    const requests = await mockForecasts(page, { delay: SLOW });
    await page.goto("/#/forecasts");

    const overview = page.getByRole("region", { name: "Chance of opening, by band and hour" });
    await expect(overview.getByRole("status")).toHaveText("Loading…");
    await expect(page.getByRole("button", { name: "12h" })).toBeEnabled();
    await expect(page.getByRole("grid")).toBeVisible({ timeout: SLOW * 2 });

    await page.getByRole("button", { name: "48h" }).click();
    await expect(overview).toHaveAttribute("aria-busy", "true");
    // The 24-hour grid stays on screen until the 48-hour answer lands.
    await expect(page.getByRole("grid").locator("[data-cell]")).toHaveCount(5 * 24);
    await expect(page.getByRole("grid").locator("[data-cell]")).toHaveCount(5 * 48, { timeout: SLOW * 2 });
    await expect(overview).toHaveAttribute("aria-busy", "false");
    expect(requests.map((url) => url.searchParams.get("horizon_hours"))).toContain("48");
});

test("a failed forecast load explains itself and retries", async ({ page }) => {
    let failing = true;
    await mockForecasts(page, { status: () => failing ? 503 : null });
    await page.goto("/#/forecasts");

    await expect(page.getByRole("alert")).toHaveText("Forecasts couldn't be loaded (503).");
    failing = false;
    await page.getByRole("button", { name: "Retry" }).click();
    await expect(page.getByRole("grid")).toBeVisible();
    await expect(page.getByRole("alert")).toHaveCount(0);
});

test("the globe works while its forecast card loads, and the card links to the full view", async ({ page }) => {
    await mockBackend(page);
    await mockForecasts(page, { delay: SLOW });
    await page.goto("/");

    const card = page.getByRole("article", { name: "Next 12 hours" });
    await expect(card.getByRole("status")).toHaveText("Loading forecasts…");
    await expect(globeObservationCount(page)).toHaveText("3");
    await page.getByLabel("Band").first().selectOption("20m");
    await expect(card).toContainText("20m FT8:", { timeout: SLOW * 2 });

    await card.getByRole("link", { name: "All forecasts" }).click();
    await expect(page).toHaveURL(/#\/forecasts\?horizon=12&band=20m$/);
    await expect(page.getByRole("grid").getByRole("rowheader")).toHaveText(["20m FT8"]);
});

test("a slow story says it's being written and can be closed meanwhile", async ({ page }) => {
    await mockBackend(page);
    await mockStories(page, { delay: SLOW });
    await page.goto("/");

    await page.getByRole("region", { name: "Anomalies on the globe" }).getByRole("button", { name: /10m FT8/ }).click();
    await page.getByRole("button", { name: "Explain this: 10m FT8" }).click();
    const panel = page.getByRole("dialog", { name: "Story: 10m FT8" });
    await expect(panel.getByRole("status")).toHaveText(/Writing the story from the evidence/);
    await expect(panel).toHaveAttribute("aria-busy", "true");
    await panel.getByRole("button", { name: "Close" }).click();
    await expect(panel).toBeHidden();

    // Opening it again waits for the answer, then shows the story.
    await page.getByRole("region", { name: "Anomalies on the globe" }).getByRole("button", { name: /10m FT8/ }).click();
    await page.getByRole("button", { name: "Explain this: 10m FT8" }).click();
    await expect(panel.getByRole("heading", { name: STORY.headline })).toBeVisible({ timeout: SLOW * 2 });
    await expect(panel).toHaveAttribute("aria-busy", "false");
});

test("when no story can be written, the evidence is shown on its own", async ({ page }) => {
    await mockBackend(page);
    await mockStories(page, {
        result: {
            status: "unavailable", story: null, evidence: STORY.evidence, gaps: STORY.gaps,
            reason: "provider_unavailable", message: "Stories can't be written right now. Here is what was measured.", retry_after_seconds: null,
        },
    });
    await page.goto("/");
    await page.getByRole("region", { name: "Anomalies on the globe" }).getByRole("button", { name: /10m FT8/ }).click();
    await page.getByRole("button", { name: "Explain this: 10m FT8" }).click();

    const panel = page.getByRole("dialog", { name: "Story: 10m FT8" });
    await expect(panel.getByText("Stories can't be written right now. Here is what was measured.")).toBeVisible();
    await expect(panel.getByRole("article", { name: "Written by AI" })).toHaveCount(0);
    await expect(panel.getByRole("region", { name: "Observed evidence" })).toContainText("10m FT8 had 2,410 reports");
    await expect(panel).toContainText("No station-level rollups for this hour.");
});
