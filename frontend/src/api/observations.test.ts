import { afterEach, expect, it, vi } from "vitest";
import { fetchObservations, fetchObservationWindow } from "./observations";

afterEach(() => vi.unstubAllGlobals());

it("requests a bounded window with the cancellation signal", async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => [] });
    vi.stubGlobal("fetch", fetch);
    const signal = new AbortController().signal;

    await fetchObservationWindow({ start_time: "2026-01-01T00:15:00.000000Z", end_time: "2026-01-01T00:30:00Z" }, signal);

    const url = fetch.mock.calls[0][0] as URL;
    expect(url.pathname).toBe("/api/v1/observations");
    expect(url.searchParams.get("start_time")).toBe("2026-01-01T00:15:00.000000Z");
    expect(url.searchParams.get("end_time")).toBe("2026-01-01T00:30:00Z");
    expect(url.searchParams.get("limit")).toBe("500");
    expect(fetch.mock.calls[0][1].signal).toBe(signal);
});

it("surfaces backend failures", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 503 }));

    await expect(fetchObservationWindow({ start_time: "a", end_time: "b" }, new AbortController().signal)).rejects.toThrow("503");
    await expect(fetchObservations()).rejects.toThrow("503");
});
