export type AnomalySeverity = "info" | "minor" | "major" | "critical";
export type AnomalyType = "propagation" | "station" | "solar";

/** A stored detector event from `GET /api/v1/anomalies` (Story 5.4). */
export interface DetectedAnomaly {
    id: string;
    anomaly_type: AnomalyType;
    subtype: string | null;
    severity: AnomalySeverity;
    score: number;
    resolution: "hour" | "day";
    bucket_start: string;
    bucket_end: string;
    dimension_type: "band" | "station" | "solar";
    dimension_key: string;
    primary_metric: string;
    direction: string;
    robust_z: number | null;
    detector_version: string;
    baseline_version: string;
    evidence: { explanation?: string; [key: string]: unknown };
    source_observations: {
        kind: "spots" | "solar_conditions";
        href: string;
        start_time: string;
        end_time: string;
        filters: Record<string, string>;
        retained: boolean;
    };
}

export interface AnomalyRange {
    start_time: string;
    end_time: string;
}

/** The API's page size limit. A full page means more events may exist. */
export const ANOMALY_PAGE_LIMIT = 500;

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

/** Events whose bucket overlaps [start_time, end_time], newest first. */
export async function fetchAnomalies(range: AnomalyRange, signal: AbortSignal): Promise<DetectedAnomaly[]> {
    const url = new URL("/api/v1/anomalies", API_BASE_URL);
    url.searchParams.set("start_time", range.start_time);
    url.searchParams.set("end_time", range.end_time);
    url.searchParams.set("limit", String(ANOMALY_PAGE_LIMIT));
    const response = await fetch(url, { signal });
    if (!response.ok)
        throw new Error(`Anomalies could not load (${response.status}).`);
    return response.json() as Promise<DetectedAnomaly[]>;
}

export interface StationLocationRecord {
    callsign: string;
    grid_square: string | null;
    latitude: number | null;
    longitude: number | null;
}

export async function fetchStation(callsign: string, signal: AbortSignal): Promise<StationLocationRecord | null> {
    const url = new URL("/api/v1/stations", API_BASE_URL);
    url.searchParams.set("callsign", callsign);
    url.searchParams.set("limit", "1");
    const response = await fetch(url, { signal });
    if (!response.ok)
        throw new Error(`Station could not load (${response.status}).`);
    const rows = await response.json() as StationLocationRecord[];
    return rows[0] ?? null;
}
