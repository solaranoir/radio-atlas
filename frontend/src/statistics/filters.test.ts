import { expect, it } from "vitest";
import { DEFAULT_FILTERS, normalizeCallsign, presetFor, solarMeasureLabel, statisticsQuery } from "./filters";

const now = Date.parse("2026-12-02T15:20:00Z");

it("ends hourly ranges at the next hour so the current bucket is included", () => {
    expect(statisticsQuery(DEFAULT_FILTERS, now)).toEqual({
        start_time: "2026-12-01T16:00:00Z",
        end_time: "2026-12-02T16:00:00Z",
        resolution: "hour",
        band: null,
        mode: null,
    });
    expect(statisticsQuery({ ...DEFAULT_FILTERS, range: "7d" }, now).start_time).toBe("2026-11-25T16:00:00Z");
});

it("uses whole UTC days for the 30-day range", () => {
    expect(statisticsQuery({ ...DEFAULT_FILTERS, range: "30d", band: "20m", mode: "CW" }, now)).toEqual({
        start_time: "2026-11-03T00:00:00Z",
        end_time: "2026-12-03T00:00:00Z",
        resolution: "day",
        band: "20m",
        mode: "CW",
    });
});

it("ends at the close of a chosen UTC day", () => {
    const query = statisticsQuery({ ...DEFAULT_FILTERS, endDate: "2026-11-30" }, now);
    expect(query).toMatchObject({ start_time: "2026-11-30T00:00:00Z", end_time: "2026-12-01T00:00:00Z" });
});

it("keeps an exact bucket boundary as the end", () => {
    expect(statisticsQuery(DEFAULT_FILTERS, Date.parse("2026-12-02T15:00:00Z")).end_time).toBe("2026-12-02T15:00:00Z");
});

it("normalizes callsigns and labels measures", () => {
    expect(normalizeCallsign("  k1abc ")).toBe("K1ABC");
    expect(normalizeCallsign("   ")).toBeNull();
    expect(solarMeasureLabel("kp_index")).toBe("Kp index");
    expect(solarMeasureLabel("aurora")).toBe("aurora");
    expect(presetFor("nope" as never).value).toBe("24h");
});
