/** Forecast view state, kept in the URL hash: `#/forecasts?horizon=48&band=10m`. */

export const HORIZONS = [6, 12, 24, 48] as const;
export const MODES = ["FT8", "FT4", "CW"] as const;
export const DIRECTIONS = ["sender", "receiver"] as const;

export interface ForecastFilters {
    horizon: number;
    /** Bands shown; empty means every band heard recently. */
    bands: string[];
    /** null means every mode. */
    mode: string | null;
    callsign: string | null;
    direction: "sender" | "receiver";
}

export const DEFAULT_FILTERS: ForecastFilters = { horizon: 24, bands: [], mode: "FT8", callsign: null, direction: "sender" };

export function filtersFromHash(hash: string): ForecastFilters {
    const query = hash.split("?")[1] ?? "";
    const params = new URLSearchParams(query);
    const horizon = Number(params.get("horizon"));
    const mode = params.get("mode");
    const direction = params.get("direction");
    const callsign = params.get("callsign")?.trim().toUpperCase() || null;
    return {
        horizon: (HORIZONS as readonly number[]).includes(horizon) ? horizon : DEFAULT_FILTERS.horizon,
        bands: params.getAll("band").filter(Boolean),
        mode: mode === "all" ? null : mode && (MODES as readonly string[]).includes(mode) ? mode : DEFAULT_FILTERS.mode,
        callsign,
        direction: direction === "receiver" ? "receiver" : "sender",
    };
}

export function hashForFilters(filters: ForecastFilters): string {
    const params = new URLSearchParams();
    if (filters.horizon !== DEFAULT_FILTERS.horizon)
        params.set("horizon", String(filters.horizon));
    for (const band of filters.bands)
        params.append("band", band);
    if (filters.mode !== DEFAULT_FILTERS.mode)
        params.set("mode", filters.mode ?? "all");
    if (filters.callsign) {
        params.set("callsign", filters.callsign);
        if (filters.direction !== "sender")
            params.set("direction", filters.direction);
    }
    const query = params.toString();
    return query ? `#/forecasts?${query}` : "#/forecasts";
}
