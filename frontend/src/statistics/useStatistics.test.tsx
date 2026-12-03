// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { StatisticsQuery } from "../api/statistics";
import { bandRow, solarFixture, stationRow } from "./testFixtures";
import { useStatistics } from "./useStatistics";

const day: StatisticsQuery = { start_time: "2026-12-01T00:00:00Z", end_time: "2026-12-02T00:00:00Z", resolution: "hour", band: null, mode: null };

type Answer = (url: URL, signal: AbortSignal) => Promise<unknown>;

/** Route each statistics endpoint to its handler; record every request. */
function serve(handlers: Record<"bands" | "stations" | "solar-correlation", Answer>) {
    const requests: { url: URL; signal: AbortSignal }[] = [];
    vi.stubGlobal("fetch", (url: URL, init: { signal: AbortSignal }) => {
        requests.push({ url, signal: init.signal });
        const endpoint = url.pathname.split("/").pop() as keyof typeof handlers;
        return handlers[endpoint](url, init.signal);
    });
    return requests;
}
const ok = (body: unknown): Answer => async () => ({ ok: true, json: async () => body });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("loads the three sections in parallel", async () => {
    const requests = serve({ bands: ok([bandRow(day.start_time, "20m", 3)]), stations: ok([stationRow("K1ABC", 1, 2)]), "solar-correlation": ok(solarFixture()) });
    const { result } = renderHook(() => useStatistics(day, null, "kp_index"));
    expect(result.current.bands).toEqual({ data: null, loading: true, error: null });

    await act(async () => { });

    expect(requests).toHaveLength(3);
    expect(result.current.bands.data).toHaveLength(1);
    expect(result.current.stations.data?.[0].callsign).toBe("K1ABC");
    expect(result.current.solar).toMatchObject({ loading: false, error: null });
});

it("keeps the previous data while new filters load, and refetches only what changed", async () => {
    let release: (value: unknown) => void = () => { };
    const requests = serve({
        bands: (url) => url.searchParams.get("band")
            ? new Promise((resolve) => { release = resolve; })
            : ok([bandRow(day.start_time, "20m", 3)])(url, new AbortController().signal),
        stations: ok([]),
        "solar-correlation": ok(solarFixture()),
    });
    const { result, rerender } = renderHook(({ query }) => useStatistics(query, null, "kp_index"), { initialProps: { query: day } });
    await act(async () => { });

    rerender({ query: { ...day, band: "20m" } });
    expect(result.current.bands).toMatchObject({ loading: true, error: null });
    expect(result.current.bands.data).toHaveLength(1);
    // Station totals have no band: changing it does not refetch them.
    expect(requests.filter((request) => request.url.pathname.endsWith("stations"))).toHaveLength(1);
    expect(requests.filter((request) => request.url.pathname.endsWith("solar-correlation"))).toHaveLength(2);

    await act(async () => release({ ok: true, json: async () => [] }));
    expect(result.current.bands).toEqual({ data: [], loading: false, error: null });
});

it("aborts an obsolete request and ignores its late answer", async () => {
    const pending: ((value: unknown) => void)[] = [];
    const requests = serve({
        bands: () => new Promise((resolve) => pending.push(resolve)),
        stations: ok([]),
        "solar-correlation": ok(solarFixture()),
    });
    const { result, rerender } = renderHook(({ query }) => useStatistics(query, null, "kp_index"), { initialProps: { query: day } });
    rerender({ query: { ...day, band: "20m" } });

    const bands = requests.filter((request) => request.url.pathname.endsWith("bands"));
    expect(bands.map((request) => request.signal.aborted)).toEqual([true, false]);

    await act(async () => pending[0]({ ok: true, json: async () => [bandRow(day.start_time, "40m", 9)] }));
    expect(result.current.bands).toEqual({ data: null, loading: true, error: null });

    await act(async () => pending[1]({ ok: true, json: async () => [bandRow(day.start_time, "20m", 3)] }));
    expect(result.current.bands.data?.[0].band).toBe("20m");
});

it("reports a failure but keeps the last good data", async () => {
    let fail = false;
    serve({
        bands: async () => fail ? { ok: false, status: 500, json: async () => ({}) } : { ok: true, json: async () => [bandRow(day.start_time, "20m", 3)] },
        stations: async () => { throw "offline"; },
        "solar-correlation": ok(solarFixture()),
    });
    const { result, rerender } = renderHook(({ query }) => useStatistics(query, null, "kp_index"), { initialProps: { query: day } });
    await act(async () => { });
    expect(result.current.stations).toEqual({ data: null, loading: false, error: "Statistics could not load." });

    fail = true;
    rerender({ query: { ...day, mode: "CW" } });
    await act(async () => { });
    expect(result.current.bands).toMatchObject({ loading: false, error: "Band statistics could not load (500)." });
    expect(result.current.bands.data).toHaveLength(1);
});
