/**
 * Chart colors for the dark dashboard surface (#0b1826).
 *
 * Categorical slots in fixed order, validated with the dataviz palette
 * checker against that surface: lightness band, chroma floor, adjacent CVD
 * separation (worst ΔE 11.1), normal-vision floor (21.1) and 3:1 contrast.
 * Colors follow the band, never its rank, so filtering never repaints a line.
 */
export const SERIES_COLORS = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b"] as const;

const BAND_COLORS: Record<string, string> = {
    "20m": SERIES_COLORS[0],
    "17m": SERIES_COLORS[1],
    "15m": SERIES_COLORS[2],
    "12m": SERIES_COLORS[3],
    "10m": SERIES_COLORS[4],
};

/** Bands outside the ingested five fold into one neutral "other" color. */
export const OTHER_COLOR = "#8b98a9";

export function bandColor(band: string): string {
    return BAND_COLORS[band] ?? OTHER_COLOR;
}

export const SENT_COLOR = SERIES_COLORS[0];
export const RECEIVED_COLOR = SERIES_COLORS[1];
