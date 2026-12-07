import { afterEach, expect, it, vi } from "vitest";
import { fetchBandForecasts, fetchStationForecasts, ForecastRequestError } from "./forecasts";

function stub(body: unknown, ok = true, status = 200) {
    const urls: URL[] = [];
    vi.stubGlobal("fetch", async (url: URL) => {
        urls.push(url);
        return { ok, status, json: async () => body };
    });
    return urls;
}

afterEach(() => vi.unstubAllGlobals());

it("requests band forecasts with repeated bands and an optional mode", async () => {
    const urls = stub({ forecasts: [], unavailable: [] });
    await fetchBandForecasts({ horizon: 12, bands: ["20m", "10m"], mode: "FT8" }, new AbortController().signal);
    await fetchBandForecasts({ horizon: 24, bands: [], mode: null }, new AbortController().signal);

    expect(urls[0].pathname).toBe("/api/v1/forecasts/bands");
    expect(urls[0].searchParams.getAll("band")).toEqual(["20m", "10m"]);
    expect(urls[0].searchParams.get("mode")).toBe("FT8");
    expect(urls[0].searchParams.get("horizon_hours")).toBe("12");
    expect([...urls[1].searchParams.keys()]).toEqual(["horizon_hours"]);
});

it("requests a station's forecast", async () => {
    const urls = stub({ forecasts: [], unavailable: [] });
    await fetchStationForecasts({ horizon: 6, callsign: "K1ABC", direction: "receiver" }, new AbortController().signal);
    expect(urls[0].pathname).toBe("/api/v1/forecasts/stations");
    expect(Object.fromEntries(urls[0].searchParams)).toEqual({ callsign: "K1ABC", direction: "receiver", horizon_hours: "6" });
});

it("passes on the API's explanation of a 422", async () => {
    stub({ error: { code: "invalid_callsign", message: "K1 ABC is not a callsign." } }, false, 422);
    const error = await fetchStationForecasts({ horizon: 6, callsign: "K1 ABC", direction: "sender" }, new AbortController().signal).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ForecastRequestError);
    expect(error).toMatchObject({ message: "K1 ABC is not a callsign.", status: 422, code: "invalid_callsign" });

    stub({ error: { code: "validation_error", message: "Request validation failed", details: [{ msg: "String should have at most 32 characters" }] } }, false, 422);
    await expect(fetchStationForecasts({ horizon: 6, callsign: "X".repeat(40), direction: "sender" }, new AbortController().signal))
        .rejects.toThrow("String should have at most 32 characters");
});

it("keeps server errors generic, even without a JSON body", async () => {
    stub({ error: { code: "forecast_unavailable", message: "internal detail" } }, false, 503);
    await expect(fetchBandForecasts({ horizon: 24, bands: [], mode: null }, new AbortController().signal))
        .rejects.toMatchObject({ message: "Forecasts couldn't be loaded (503).", code: "forecast_unavailable" });

    vi.stubGlobal("fetch", async () => ({ ok: false, status: 502, json: async () => { throw new SyntaxError("not json"); } }));
    await expect(fetchBandForecasts({ horizon: 24, bands: [], mode: null }, new AbortController().signal))
        .rejects.toMatchObject({ message: "Forecasts couldn't be loaded (502).", code: null });
});
