import type { ConfidenceLevel, ForecastHour } from "../api/forecasts";
import type { TooltipRow } from "../statistics/charts/ChartCard";

/**
 * Chance-of-opening fills, least likely first: one blue ramp that rises out
 * of the chart surface (#0b1826), so unlikely hours recede and likely ones
 * stand out without the grid turning into a wall of colour. The four upper
 * steps pass the dataviz checker as an ordinal ramp on that surface; the
 * first sits close to the surface on purpose (see docs/ux/Forecast_UI.md).
 * The brightest step stays at or below the series blue used on Statistics.
 */
export const PROBABILITY_STEPS = ["#13263b", "#0f4a96", "#1b64be", "#257de0", "#519ced"] as const;
export const PROBABILITY_LABELS = ["0–20%", "20–40%", "40–60%", "60–80%", "80–100%"] as const;

export function probabilityStep(probability: number): number {
    return Math.min(Math.floor(Math.max(probability, 0) * 5), 4);
}

export function probabilityColor(probability: number): string {
    return PROBABILITY_STEPS[probabilityStep(probability)];
}

export function formatPercent(probability: number): string {
    return `${Math.round(probability * 100)}%`;
}

export function formatReports(value: number): string {
    return Math.round(value).toLocaleString("en-US");
}

export const CONFIDENCE_LABEL: Record<ConfidenceLevel, string> = {
    high: "High confidence",
    medium: "Medium confidence",
    low: "Low confidence",
};

export function utcHour(iso: string): number {
    return new Date(iso).getUTCHours();
}

export function formatUtcHour(iso: string): string {
    return `${String(utcHour(iso)).padStart(2, "0")}:00 UTC`;
}

export function formatLocalHour(iso: string, timeZone?: string): string {
    return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone });
}

export const OPEN_AT = 0.5;

/**
 * The longest run of hours at 50% or more, in words.
 * "Best 14–18 UTC" (the end is the end of the last hour); "Likely ..." when
 * most of the run is low confidence; "Unlikely to open" when no hour reaches 50%.
 */
export function bestHours(hours: readonly ForecastHour[]): string {
    let best: [number, number] | null = null;
    let start = -1;
    hours.forEach((hour, index) => {
        const open = hour.opening_probability >= OPEN_AT;
        if (open && start < 0)
            start = index;
        if ((!open || index === hours.length - 1) && start >= 0) {
            const end = open ? index : index - 1;
            if (!best || end - start > best[1] - best[0])
                best = [start, end];
            start = -1;
        }
    });
    if (!best)
        return "Unlikely to open";
    const [first, last] = best as [number, number];
    const run = hours.slice(first, last + 1);
    const low = run.filter((hour) => hour.confidence.level === "low").length;
    const word = low * 2 > run.length ? "Likely" : "Best";
    const endHour = (utcHour(hours[last].start) + 1) % 24;
    return `${word} ${String(utcHour(hours[first].start)).padStart(2, "0")}–${String(endHour).padStart(2, "0")} UTC`;
}

/** Tooltip lines for one hour, shared by the grid and the charts. */
export function hourRows(hour: ForecastHour): TooltipRow[] {
    const rows: TooltipRow[] = [{ key: "chance", label: "chance of opening", value: formatPercent(hour.opening_probability) }];
    if (hour.activity) {
        rows.push({ key: "expected", label: "reports expected", value: formatReports(hour.activity.expected) });
        rows.push({
            key: "range",
            label: `range (${formatPercent(hour.activity.coverage)} of outcomes)`,
            value: `${formatReports(hour.activity.lower)}–${formatReports(hour.activity.upper)}`,
        });
    }
    else {
        rows.push({ key: "range", label: "too little history for a range", value: "No range" });
    }
    rows.push({ key: "confidence", label: hour.confidence.reasons[0] ?? "", value: CONFIDENCE_LABEL[hour.confidence.level] });
    return rows;
}

export function hourTitle(hour: ForecastHour): string {
    return `${formatUtcHour(hour.start)} (${formatLocalHour(hour.start)} local)`;
}
