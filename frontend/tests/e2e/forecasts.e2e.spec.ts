import { expect, type Page, test } from "@playwright/test";

/** A realistic day: 20m opens mid-morning to evening, 10m briefly, 160m has no history. */
function hours(start: Date, horizon: number, peakHour: number, width: number, scale: number) {
    return Array.from({ length: horizon }, (_, index) => {
        const time = new Date(start.getTime() + index * 3_600_000);
        const distance = Math.min(Math.abs(time.getUTCHours() - peakHour), 24 - Math.abs(time.getUTCHours() - peakHour));
        const probability = Math.max(0.02, Math.min(0.97, Math.exp(-(distance ** 2) / (2 * width ** 2))));
        const expected = scale * probability;
        const level = index < 6 ? "high" : index < 18 ? "medium" : "low";
        return {
            start: time.toISOString(),
            opening_probability: Number(probability.toFixed(2)),
            activity: { expected, lower: expected * 0.7, upper: expected * 1.35, coverage: 0.84 },
            confidence: { level, score: 0.5, reasons: level === "high" ? [] : ["Fewer comparable days with data."] },
        };
    });
}

function forecast(band: string, start: Date, horizon: number, peakHour: number, width: number, scale: number) {
    return {
        target: { kind: "band", label: `${band} FT8`, band, mode: "FT8", callsign: null, direction: null },
        issued_at: new Date(start.getTime() - 40 * 60_000).toISOString(),
        data_through: new Date(start.getTime() - 3_600_000).toISOString(),
        expires_at: new Date(start.getTime() + 5 * 60_000).toISOString(),
        model: { name: "seasonal_baseline", version: "3" },
        opening_definition: "opening-v2",
        opening_threshold: Math.round(scale * 0.25),
        opening_description: `${band} FT8 is open in an hour with at least ${Math.round(scale * 0.25).toLocaleString("en-US")} reports (25% of its typical daily peak).`,
        method_notes: ["Same hour on each of the last 28 days, recent days counting more."],
        hours: hours(start, horizon, peakHour, width, scale),
    };
}

async function mockForecasts(page: Page): Promise<URL[]> {
    const requests: URL[] = [];
    await page.route("**/api/v1/forecasts/**", async (route) => {
        const url = new URL(route.request().url());
        requests.push(url);
        const horizon = Number(url.searchParams.get("horizon_hours") ?? 24);
        const start = new Date();
        start.setUTCMinutes(0, 0, 0);
        start.setTime(start.getTime() + 3_600_000);
        await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
                forecasts: [
                    forecast("20m", start, horizon, 16, 4, 120_000),
                    forecast("17m", start, horizon, 15, 3, 60_000),
                    forecast("15m", start, horizon, 15, 2.5, 50_000),
                    forecast("12m", start, horizon, 14, 2, 20_000),
                    forecast("10m", start, horizon, 14, 1.5, 120_000),
                ],
                unavailable: [{
                    target: { kind: "band", label: "160m FT8", band: "160m", mode: "FT8", callsign: null, direction: null },
                    reason: "no_history",
                    message: "No reports for 160m FT8 in the 30 days before now.",
                }],
            }),
        });
    });
    return requests;
}

test("forecasts: overview, detail, keyboard and URL", async ({ page }) => {
    const requests = await mockForecasts(page);
    await page.goto("/#/forecasts");

    const grid = page.getByRole("grid");
    await expect(grid.getByRole("rowheader")).toHaveText(["160m FT8", "20m FT8", "17m FT8", "15m FT8", "12m FT8", "10m FT8"]);
    await expect(grid.getByText(/No forecast: No reports for 160m/)).toBeVisible();
    await expect(page.getByRole("heading", { level: 2, name: "20m FT8" })).toBeVisible();
    const detail = page.locator(".forecast-detail");
    await detail.getByRole("img", { name: /expected reports/ }).hover({ position: { x: 300, y: 100 } });

    await grid.getByRole("button", { name: "10m FT8" }).click();
    await expect(page.getByRole("heading", { level: 2, name: "10m FT8" })).toBeVisible();

    await grid.locator("[data-cell]").first().focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("status").filter({ hasText: "chance of opening" })).toBeVisible();

    await page.getByRole("button", { name: "48h" }).click();
    await expect(page).toHaveURL(/#\/forecasts\?horizon=48$/);
    await expect.poll(() => requests.at(-1)?.searchParams.get("horizon_hours")).toBe("48");

    await page.goBack();
    await expect(page).toHaveURL(/#\/forecasts$/);

    await page.setViewportSize({ width: 390, height: 844 });
});
