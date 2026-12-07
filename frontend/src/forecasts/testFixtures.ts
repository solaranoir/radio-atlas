import type { ConfidenceLevel, Forecast, ForecastHour, ForecastTarget, UnavailableForecast } from "../api/forecasts";

export const ISSUED = "2026-12-02T10:20:00Z";

export function hourAt(hour: number): string {
    return new Date(Date.UTC(2026, 11, 2, 11 + hour)).toISOString().replace(".000Z", "Z");
}

export function forecastHour(index: number, probability: number, level: ConfidenceLevel = "high", activity = true): ForecastHour {
    return {
        start: hourAt(index),
        opening_probability: probability,
        activity: activity ? { expected: 40_000 * probability, lower: 30_000 * probability, upper: 52_000 * probability, coverage: 0.84 } : null,
        confidence: {
            level: activity ? level : "low",
            score: level === "high" ? 0.9 : level === "medium" ? 0.6 : 0.2,
            reasons: level === "high" ? [] : ["No data for the last 14 hours."],
        },
    };
}

export function bandTarget(band: string, mode = "FT8"): ForecastTarget {
    return { kind: "band", label: `${band} ${mode}`, band, mode, callsign: null, direction: null };
}

export function bandForecast(band: string, probabilities: readonly number[], options: { mode?: string; level?: ConfidenceLevel; activity?: boolean } = {}): Forecast {
    return {
        target: bandTarget(band, options.mode),
        issued_at: ISSUED,
        data_through: "2026-12-02T10:00:00Z",
        expires_at: "2026-12-02T11:05:00Z",
        model: { name: "seasonal_baseline", version: "3" },
        opening_definition: "opening-v2",
        opening_threshold: 30_560,
        opening_description: `${band} ${options.mode ?? "FT8"} is open in an hour with at least 30,560 reports (25% of its typical daily peak).`,
        method_notes: ["Same hour on each of the last 28 days, recent days counting more."],
        hours: probabilities.map((probability, index) => forecastHour(index, probability, options.level, options.activity ?? true)),
    };
}

export function unavailableBand(band: string, message = `No reports for ${band} FT8 in the 30 days before now.`): UnavailableForecast {
    return { target: bandTarget(band), reason: "no_history", message };
}

export function stationForecast(callsign: string, probabilities: readonly number[]): Forecast {
    return {
        ...bandForecast("20m", probabilities),
        target: { kind: "station", label: `${callsign} as sender`, band: null, mode: null, callsign, direction: "sender" },
        opening_threshold: null,
        opening_description: `${callsign} is on the air in an hour with at least 1 report as sender.`,
    };
}
