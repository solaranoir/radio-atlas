/** The forecast API (`GET /api/v1/forecasts/bands` and `/stations`). */

export type ConfidenceLevel = "high" | "medium" | "low";

export interface ForecastTarget {
    kind: "band" | "station";
    label: string;
    band: string | null;
    mode: string | null;
    callsign: string | null;
    direction: "sender" | "receiver" | null;
}

export interface ForecastHour {
    start: string;
    opening_probability: number;
    activity: { expected: number; lower: number; upper: number; coverage: number } | null;
    confidence: {
        level: ConfidenceLevel;
        score: number;
        reasons: string[];
    };
}

export interface Forecast {
    target: ForecastTarget;
    issued_at: string;
    data_through: string;
    expires_at: string;
    model: { name: string; version: string };
    opening_definition: string;
    opening_threshold: number | null;
    opening_description: string;
    method_notes: string[];
    hours: ForecastHour[];
}

export interface UnavailableForecast {
    target: ForecastTarget;
    reason: string;
    message: string;
}

export interface Forecasts {
    forecasts: Forecast[];
    unavailable: UnavailableForecast[];
}

export interface BandForecastQuery {
    horizon: number;
    bands: readonly string[];
    mode: string | null;
}

export interface StationForecastQuery {
    horizon: number;
    callsign: string;
    direction: "sender" | "receiver";
}

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

/** An error the API explained (a 422's message), or a generic one. */
export class ForecastRequestError extends Error {
    readonly status: number;
    readonly code: string | null;

    constructor(message: string, status: number, code: string | null) {
        super(message);
        this.status = status;
        this.code = code;
    }
}

async function getForecasts(path: string, params: [string, string][], signal: AbortSignal): Promise<Forecasts> {
    const url = new URL(path, API_BASE_URL);
    for (const [key, value] of params)
        url.searchParams.append(key, value);
    const response = await fetch(url, { signal });
    if (!response.ok) {
        let code: string | null = null;
        let message = `Forecasts couldn't be loaded (${response.status}).`;
        try {
            const body = await response.json() as { error?: { code?: string; message?: string; details?: { msg?: string }[] } };
            code = body.error?.code ?? null;
            const detail = body.error?.details?.[0]?.msg;
            if (response.status === 422)
                message = detail ?? body.error?.message ?? message;
        }
        catch {
            // Not JSON: keep the generic message.
        }
        throw new ForecastRequestError(message, response.status, code);
    }
    return response.json() as Promise<Forecasts>;
}

export function fetchBandForecasts(query: BandForecastQuery, signal: AbortSignal): Promise<Forecasts> {
    const params: [string, string][] = [["horizon_hours", String(query.horizon)]];
    for (const band of query.bands)
        params.push(["band", band]);
    if (query.mode)
        params.push(["mode", query.mode]);
    return getForecasts("/api/v1/forecasts/bands", params, signal);
}

export function fetchStationForecasts(query: StationForecastQuery, signal: AbortSignal): Promise<Forecasts> {
    return getForecasts(
        "/api/v1/forecasts/stations",
        [["callsign", query.callsign], ["direction", query.direction], ["horizon_hours", String(query.horizon)]],
        signal,
    );
}
