import { afterEach, expect, it, vi } from "vitest";
import { fetchAnomalies, fetchStation } from "./anomalies";

afterEach(() => vi.unstubAllGlobals());

it("asks for overlapping events with the page limit and signal", async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => [] });
    vi.stubGlobal("fetch", fetch);
    const signal = new AbortController().signal;

    await fetchAnomalies({ start_time: "2026-01-01T00:00:00Z", end_time: "2026-01-02T00:00:00Z" }, signal);

    const url = fetch.mock.calls[0][0] as URL;
    expect(url.pathname).toBe("/api/v1/anomalies");
    expect(url.searchParams.get("start_time")).toBe("2026-01-01T00:00:00Z");
    expect(url.searchParams.get("end_time")).toBe("2026-01-02T00:00:00Z");
    expect(url.searchParams.get("limit")).toBe("500");
    expect(fetch.mock.calls[0][1].signal).toBe(signal);
});

it("looks up one station by callsign and surfaces failures", async () => {
    const station = { callsign: "K1ABC", grid_square: "FN42", latitude: null, longitude: null };
    const fetch = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => [station] })
        .mockResolvedValueOnce({ ok: true, json: async () => [] })
        .mockResolvedValue({ ok: false, status: 503 });
    vi.stubGlobal("fetch", fetch);
    const signal = new AbortController().signal;

    expect(await fetchStation("K1ABC", signal)).toEqual(station);
    expect((fetch.mock.calls[0][0] as URL).searchParams.get("callsign")).toBe("K1ABC");
    expect(await fetchStation("N0NE", signal)).toBeNull();
    await expect(fetchStation("K1ABC", signal)).rejects.toThrow("503");
    await expect(fetchAnomalies({ start_time: "a", end_time: "b" }, signal)).rejects.toThrow("503");
});
