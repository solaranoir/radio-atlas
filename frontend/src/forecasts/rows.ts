import type { Forecast, ForecastTarget, Forecasts } from "../api/forecasts";
import { bandColor } from "../statistics/palette";
import type { GridRow } from "./ProbabilityGrid";

/** Wavelength in metres, for band order (longest first); unknown bands last. */
function metres(band: string | null): number {
    const match = band?.match(/^(\d+(?:\.\d+)?)(c?m)$/);
    if (!match)
        return -1;
    return Number(match[1]) / (match[2] === "cm" ? 100 : 1);
}

function keyColor(band: string | null): string | undefined {
    return band ? bandColor(band) : undefined;
}

export function targetKey(target: ForecastTarget): string {
    return target.label;
}

/** Rows in band order (never by probability, so a row never moves), unavailable targets included. */
export function gridRows(data: Forecasts, bands: readonly string[]): GridRow[] {
    const rows: (GridRow & { band: string | null; mode: string | null })[] = [
        ...data.forecasts.map((forecast) => ({ key: targetKey(forecast.target), label: forecast.target.label, hours: forecast.hours, band: forecast.target.band, mode: forecast.target.mode, color: keyColor(forecast.target.band) })),
        ...data.unavailable.map((item) => ({ key: targetKey(item.target), label: item.target.label, hours: null, message: item.message, band: item.target.band, mode: item.target.mode, color: keyColor(item.target.band) })),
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

export interface BandSeries {
    key: string;
    label: string;
    values: (number | null)[];
}

/**
 * Expected reports per band per hour, summing a band's modes, in band order.
 * An hour is null (a gap) when none of the band's forecasts estimate it.
 */
export function bandSeries(forecasts: readonly Forecast[]): { times: number[]; series: BandSeries[] } {
    const times = [...new Set(forecasts.flatMap((forecast) => forecast.hours.map((hour) => Date.parse(hour.start))))].sort((a, b) => a - b);
    const index = new Map(times.map((time, position) => [time, position]));
    const byBand = new Map<string, (number | null)[]>();
    for (const forecast of forecasts) {
        const band = forecast.target.band;
        if (!band || !forecast.hours.some((hour) => hour.activity))
            continue;
        const values = byBand.get(band) ?? times.map(() => null);
        for (const hour of forecast.hours) {
            if (!hour.activity)
                continue;
            const at = index.get(Date.parse(hour.start))!;
            values[at] = (values[at] ?? 0) + hour.activity.expected;
        }
        byBand.set(band, values);
    }
    const series = [...byBand.entries()]
        .sort(([a], [b]) => metres(b) - metres(a))
        .map(([band, values]) => ({ key: band, label: band, values }));
    return { times, series };
}
