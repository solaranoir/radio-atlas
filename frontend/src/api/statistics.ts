export type StatisticsResolution = "hour" | "day";

export interface SignalQuality {
    snr_sample_count: number;
    snr_coverage: number | null;
    average_snr_db: number | null;
    minimum_snr_db: number | null;
    maximum_snr_db: number | null;
}

/** One band and mode bucket from `GET /api/v1/statistics/bands`. */
export interface BandStatistics {
    bucket_start: string;
    bucket_end: string;
    resolution: StatisticsResolution;
    band: string;
    mode: string;
    activity: {
        observation_count: number;
        active_station_count: number;
        baseline_observation_count: number | null;
        opening_strength: number | null;
    };
    signal_quality: SignalQuality;
}

/** One station's totals over the range from `GET /api/v1/statistics/stations`. */
export interface StationStatistics {
    callsign: string;
    activity: {
        sender_activity: number;
        receiver_activity: number;
        total_station_activity: number;
    };
    signal_quality: SignalQuality;
}

export interface SolarCorrelationPoint {
    bucket_start: string;
    solar_value: number;
    observation_count: number;
    average_snr_db: number | null;
}

export interface Correlation {
    correlation: number | null;
    sample_count: number;
}

export interface SolarCorrelation {
    observation_type: string;
    activity: Correlation;
    signal_quality: Correlation;
    points: SolarCorrelationPoint[];
}

export interface StatisticsQuery {
    start_time: string;
    end_time: string;
    resolution: StatisticsResolution;
    band: string | null;
    mode: string | null;
}

/** Busiest stations shown on the dashboard. */
export const TOP_STATION_LIMIT = 15;

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

async function getJson<T>(path: string, params: Record<string, string | null>, signal: AbortSignal, what: string): Promise<T> {
    const url = new URL(path, API_BASE_URL);
    for (const [key, value] of Object.entries(params))
        if (value !== null)
            url.searchParams.set(key, value);
    const response = await fetch(url, { signal });
    if (!response.ok)
        throw new Error(`${what} could not load (${response.status}).`);
    return response.json() as Promise<T>;
}

function rangeParams(query: StatisticsQuery): Record<string, string> {
    return { start_time: query.start_time, end_time: query.end_time, resolution: query.resolution };
}

export function fetchBandStatistics(query: StatisticsQuery, signal: AbortSignal): Promise<BandStatistics[]> {
    return getJson("/api/v1/statistics/bands", { ...rangeParams(query), band: query.band, mode: query.mode }, signal, "Band statistics");
}

/** The busiest stations, busiest first, or one station when ``callsign`` is set. */
export function fetchStationStatistics(query: StatisticsQuery, callsign: string | null, signal: AbortSignal): Promise<StationStatistics[]> {
    return getJson(
        "/api/v1/statistics/stations",
        { ...rangeParams(query), callsign, limit: callsign ? null : String(TOP_STATION_LIMIT) },
        signal,
        "Station statistics",
    );
}

export function fetchSolarCorrelation(query: StatisticsQuery, observationType: string, signal: AbortSignal): Promise<SolarCorrelation> {
    return getJson(
        "/api/v1/statistics/solar-correlation",
        { ...rangeParams(query), observation_type: observationType, band: query.band, mode: query.mode },
        signal,
        "Solar correlation",
    );
}
