import { expect, test, type Page } from "@playwright/test";
import { mockBackend, PEAK, shift, type MockBackend } from "./helpers/mockBackend";

const ANOMALY = {
    id: "a1", anomaly_type: "propagation", subtype: null, severity: "major", score: 0.71, resolution: "hour",
    bucket_start: PEAK, bucket_end: shift(PEAK, 60), dimension_type: "band", dimension_key: "band=10m|mode=FT8",
    primary_metric: "observation_count", direction: "high", robust_z: 5.8,
    detector_version: "composite-v1", baseline_version: "seasonal-mad-v1",
    evidence: { explanation: "observation_count is 2,410 against an expected 380." },
    source_observations: { kind: "spots", href: "/api/v1/anomalies/a1/observations", start_time: PEAK, end_time: shift(PEAK, 60), filters: { band: "10m", mode: "FT8" }, retained: true },
};

function evidence(id: string, statement: string, retained: boolean, metric: { name: string; value: number; unit: string; expected: number | null }) {
    return {
        id, kind: "band_activity", statement, confidence: "high",
        detail: {
            window_start: PEAK, window_end: shift(PEAK, 60), metrics: [metric],
            source: { type: "rollup", table: "analytics_band_hourly" },
            observations: { kind: "spots", start_time: PEAK, end_time: shift(PEAK, 60), filters: { band: "10m" }, retained },
            confidence: { level: "high" },
        },
    };
}

const STORY = {
    id: "8d2c6e1a-0b7f-4c1e-9a43-5f6e2d1c7b90",
    subject: { type: "anomaly", start_time: PEAK, end_time: shift(PEAK, 60) },
    headline: "10m FT8 opened far beyond its usual level",
    sections: [
        { kind: "observation", text: "", citations: ["ev_band"], sentences: [{ text: "10m FT8 had 2,410 reports in the hour, against an expected 380.", citations: ["ev_band"] }] },
        { kind: "explanation", text: "", citations: ["ev_flux"], sentences: [{ text: "Solar flux was 182 that day.", citations: ["ev_flux"] }, { text: "High flux likely helped 10m open.", citations: ["ev_flux", "ev_band"] }] },
        { kind: "context", text: "", citations: [], sentences: [{ text: "10m is often the first band to benefit from high solar activity.", citations: [] }] },
    ],
    confidence: "medium", enough_evidence: true,
    limitations: "The evidence does not show which paths opened.",
    template: "qso_story@1", model: "claude-haiku-5-5", generated_at: shift(PEAK, 90),
    evidence: [
        evidence("ev_band", "10m FT8 had 2,410 reports, 01:00-02:00 UTC.", true, { name: "observation_count", value: 2410, unit: "reports", expected: 380 }),
        evidence("ev_flux", "Solar flux was 182 on Nov 29.", false, { name: "solar_flux", value: 182, unit: "sfu", expected: null }),
    ],
    gaps: [{ kind: "station_activity", reason: "No station-level rollups for this hour." }],
};

interface StoryCalls {
    requests: Record<string, unknown>[];
    flags: Record<string, unknown>[];
}

async function mockStories(page: Page, options: { status?: number } = {}): Promise<StoryCalls> {
    const calls: StoryCalls = { requests: [], flags: [] };
    await page.route("**/api/v1/anomalies?*", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([ANOMALY]) }));
    await page.route("**/api/v1/qso-stories?*", async (route) => {
        calls.requests.push(route.request().postDataJSON() as Record<string, unknown>);
        if (options.status)
            return route.fulfill({ status: options.status, contentType: "application/json", body: JSON.stringify({ error: { code: "qso_stories_unavailable", message: "off" } }) });
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "generated", story: STORY, evidence: null, gaps: null, reason: null, message: null, retry_after_seconds: null }) });
    });
    await page.route("**/api/v1/qso-stories/*/flags", async (route) => {
        calls.flags.push(route.request().postDataJSON() as Record<string, unknown>);
        await route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ received: true, message: "Thanks. Someone will review this story." }) });
    });
    return calls;
}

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
