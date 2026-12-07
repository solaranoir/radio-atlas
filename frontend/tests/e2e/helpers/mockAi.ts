import type { Page } from "@playwright/test";
import { PEAK, shift } from "./mockBackend";

/**
 * Scripted AI-feature endpoints for browser tests: forecasts and QSO Stories.
 * Nothing here reaches a model; every answer is a fixture.
 */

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

export interface MockOptions {
    /** Milliseconds before each response. */
    delay?: number;
    /** Answer with this error status instead (until cleared). */
    status?: () => number | null;
}

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export async function mockForecasts(page: Page, options: MockOptions = {}): Promise<URL[]> {
    const requests: URL[] = [];
    await page.route("**/api/v1/forecasts/**", async (route) => {
        const url = new URL(route.request().url());
        requests.push(url);
        if (options.delay)
            await pause(options.delay);
        const status = options.status?.();
        if (status)
            return route.fulfill({ status, contentType: "application/json", body: JSON.stringify({ error: { code: "forecast_unavailable", message: "x" } }) });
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

export const ANOMALY = {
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

export const STORY = {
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

export interface StoryCalls {
    requests: Record<string, unknown>[];
    flags: Record<string, unknown>[];
}

export async function mockStories(page: Page, options: { status?: number; delay?: number; result?: Record<string, unknown> } = {}): Promise<StoryCalls> {
    const calls: StoryCalls = { requests: [], flags: [] };
    await page.route("**/api/v1/anomalies?*", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([ANOMALY]) }));
    await page.route("**/api/v1/qso-stories?*", async (route) => {
        calls.requests.push(route.request().postDataJSON() as Record<string, unknown>);
        if (options.delay)
            await pause(options.delay);
        if (options.status)
            return route.fulfill({ status: options.status, contentType: "application/json", body: JSON.stringify({ error: { code: "qso_stories_unavailable", message: "off" } }) });
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(options.result ?? { status: "generated", story: STORY, evidence: null, gaps: null, reason: null, message: null, retry_after_seconds: null }) });
    });
    await page.route("**/api/v1/qso-stories/*/flags", async (route) => {
        calls.flags.push(route.request().postDataJSON() as Record<string, unknown>);
        await route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ received: true, message: "Thanks. Someone will review this story." }) });
    });
    return calls;
}
