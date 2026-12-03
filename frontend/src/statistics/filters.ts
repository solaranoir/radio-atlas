import type { StatisticsQuery, StatisticsResolution } from "../api/statistics";

/** Bands and modes the PSK Reporter ingestion subscribes to (render.yaml). */
export const DASHBOARD_BANDS = ["10m", "12m", "15m", "17m", "20m"] as const;
export const DASHBOARD_MODES = ["FT8", "FT4", "CW"] as const;

export const SOLAR_MEASURES = [
    { value: "kp_index", label: "Kp index" },
    { value: "solar_flux", label: "Solar flux (10.7 cm)" },
    { value: "sunspot_number", label: "Sunspot number" },
] as const;

export type SolarMeasure = (typeof SOLAR_MEASURES)[number]["value"];

export const RANGE_PRESETS = [
    { value: "24h", label: "Last 24 hours", hours: 24, resolution: "hour" },
    { value: "7d", label: "Last 7 days", hours: 7 * 24, resolution: "hour" },
    { value: "30d", label: "Last 30 days", hours: 30 * 24, resolution: "day" },
] as const satisfies readonly { value: string; label: string; hours: number; resolution: StatisticsResolution }[];

export type RangePreset = (typeof RANGE_PRESETS)[number]["value"];

export interface DashboardFilters {
    range: RangePreset;
    /** A UTC day (YYYY-MM-DD) the range ends with, or null for now. */
    endDate: string | null;
    band: string | null;
    mode: string | null;
    solarMeasure: SolarMeasure;
    callsign: string | null;
}

export const DEFAULT_FILTERS: DashboardFilters = {
    range: "24h",
    endDate: null,
    band: null,
    mode: null,
    solarMeasure: "kp_index",
    callsign: null,
};

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;

function iso(milliseconds: number): string {
    return new Date(milliseconds).toISOString().replace(".000Z", "Z");
}

export function presetFor(range: RangePreset) {
    return RANGE_PRESETS.find((preset) => preset.value === range) ?? RANGE_PRESETS[0];
}

/**
 * The API query for the filters. The range ends at the next bucket boundary
 * after ``now`` (or after the chosen UTC day) so the current, partial bucket is
 * included and every bucket in range is whole.
 */
export function statisticsQuery(filters: DashboardFilters, now: number): StatisticsQuery {
    const preset = presetFor(filters.range);
    const bucket = preset.resolution === "hour" ? HOUR_MS : DAY_MS;
    const anchor = filters.endDate ? Date.parse(`${filters.endDate}T00:00:00Z`) + DAY_MS : now;
    const end = Math.ceil(anchor / bucket) * bucket;
    return {
        start_time: iso(end - preset.hours * HOUR_MS),
        end_time: iso(end),
        resolution: preset.resolution,
        band: filters.band,
        mode: filters.mode,
    };
}

/** Callsigns are stored upper case; blank means no station filter. */
export function normalizeCallsign(value: string): string | null {
    const callsign = value.trim().toUpperCase();
    return callsign || null;
}

export function solarMeasureLabel(measure: string): string {
    return SOLAR_MEASURES.find((item) => item.value === measure)?.label ?? measure;
}
