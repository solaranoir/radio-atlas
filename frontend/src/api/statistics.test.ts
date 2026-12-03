import { afterEach, expect, it, vi } from "vitest";
import { fetchBandStatistics, fetchSolarCorrelation, fetchStationStatistics, TOP_STATION_LIMIT, type StatisticsQuery } from "./statistics";

const query: StatisticsQuery = { start_time: "2026-11-30T00:00:00Z", end_time: "2026-12-01T00:00:00Z", resolution: "hour", band: null, mode: null };

function stub(body: unknown, ok = true, status = 200) {
    const urls: URL[] = [];
    vi.stubGlobal("fetch", async (url: URL) => {
        urls.push(url);
        return { ok, status, json: async () => body };
    });
    return urls;
}

afterEach(() => vi.unstubAllGlobals());

it("requests band statistics with only the filters that are set", async () => {
    const urls = stub([]);
    await fetchBandStatistics(query, new AbortController().signal);
    await fetchBandStatistics({ ...query, band: "20m", mode: "FT8", resolution: "day" }, new AbortController().signal);

    expect(urls[0].pathname).toBe("/api/v1/statistics/bands");
    expect(Object.fromEntries(urls[0].searchParams)).toEqual({ start_time: query.start_time, end_time: query.end_time, resolution: "hour" });
    expect(Object.fromEntries(urls[1].searchParams)).toMatchObject({ band: "20m", mode: "FT8", resolution: "day" });
});

it("asks for the busiest stations, or one station without a limit", async () => {
    const urls = stub([]);
    await fetchStationStatistics({ ...query, band: "20m" }, null, new AbortController().signal);
    await fetchStationStatistics(query, "K1ABC", new AbortController().signal);

    expect(urls[0].searchParams.get("limit")).toBe(String(TOP_STATION_LIMIT));
    // Station rollups are not split by band: the band filter is not sent.
    expect(urls[0].searchParams.has("band")).toBe(false);
    expect(urls[1].searchParams.get("callsign")).toBe("K1ABC");
    expect(urls[1].searchParams.has("limit")).toBe(false);
});

it("requests the solar correlation for a measure and band", async () => {
    const urls = stub({ points: [] });
    await fetchSolarCorrelation({ ...query, band: "15m" }, "solar_flux", new AbortController().signal);

    expect(urls[0].pathname).toBe("/api/v1/statistics/solar-correlation");
    expect(urls[0].searchParams.get("observation_type")).toBe("solar_flux");
    expect(urls[0].searchParams.get("band")).toBe("15m");
});

it("reports a failed response with its status", async () => {
    stub({}, false, 503);
    await expect(fetchBandStatistics(query, new AbortController().signal)).rejects.toThrow("Band statistics could not load (503).");
});
