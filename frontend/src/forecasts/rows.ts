import type { ForecastTarget, Forecasts } from "../api/forecasts";
import type { GridRow } from "./ProbabilityGrid";

/** Wavelength in metres, for band order (longest first); unknown bands last. */
function metres(band: string | null): number {
    const match = band?.match(/^(\d+(?:\.\d+)?)(c?m)$/);
    if (!match)
        return -1;
    return Number(match[1]) / (match[2] === "cm" ? 100 : 1);
}

export function targetKey(target: ForecastTarget): string {
    return target.label;
}

/** Rows in band order (never by probability, so a row never moves), unavailable targets included. */
export function gridRows(data: Forecasts, bands: readonly string[]): GridRow[] {
    const rows: (GridRow & { band: string | null; mode: string | null })[] = [
        ...data.forecasts.map((forecast) => ({ key: targetKey(forecast.target), label: forecast.target.label, hours: forecast.hours, band: forecast.target.band, mode: forecast.target.mode })),
        ...data.unavailable.map((item) => ({ key: targetKey(item.target), label: item.target.label, hours: null, message: item.message, band: item.target.band, mode: item.target.mode })),
    ];
    return rows
        .filter((row) => !bands.length || (row.band !== null && bands.includes(row.band)))
        .sort((a, b) => metres(b.band) - metres(a.band) || (a.mode ?? "").localeCompare(b.mode ?? ""));
}

export function bandsIn(data: Forecasts | null): string[] {
    if (!data)
        return [];
    const all = [...data.forecasts, ...data.unavailable].map((item) => item.target.band).filter((band): band is string => band !== null);
    return [...new Set(all)].sort((a, b) => metres(b) - metres(a));
}
