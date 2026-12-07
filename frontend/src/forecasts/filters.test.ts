import { expect, it } from "vitest";
import { DEFAULT_FILTERS, filtersFromHash, hashForFilters } from "./filters";

it("reads defaults from a bare hash and ignores bad values", () => {
    expect(filtersFromHash("#/forecasts")).toEqual(DEFAULT_FILTERS);
    expect(filtersFromHash("#/forecasts?horizon=7&mode=SSTV&direction=up")).toEqual(DEFAULT_FILTERS);
});

it("round-trips every setting through the URL", () => {
    const filters = { horizon: 48, bands: ["20m", "10m"], mode: null, callsign: "K1ABC", direction: "receiver" as const };
    const hash = hashForFilters(filters);
    expect(hash).toBe("#/forecasts?horizon=48&band=20m&band=10m&mode=all&callsign=K1ABC&direction=receiver");
    expect(filtersFromHash(hash)).toEqual(filters);
    expect(hashForFilters(DEFAULT_FILTERS)).toBe("#/forecasts");
});

it("normalizes the callsign", () => {
    expect(filtersFromHash("#/forecasts?callsign=%20k1abc%20").callsign).toBe("K1ABC");
    expect(filtersFromHash("#/forecasts?callsign=").callsign).toBeNull();
});
