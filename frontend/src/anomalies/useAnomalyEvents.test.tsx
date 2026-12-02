// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { DetectedAnomaly } from "../api/anomalies";
import { anomalyFixture } from "./testFixtures";
import { useAnomalyEvents } from "./useAnomalyEvents";

const day = { start_time: "2026-01-01T00:00:00Z", end_time: "2026-01-02T00:00:00Z" };
const later = { start_time: "2026-01-02T00:00:00Z", end_time: "2026-01-03T00:00:00Z" };

/** Stubs `fetch` for one test; each request takes the next queued answer. */
function serve(...answers: Array<() => Promise<unknown>>) {
    const requests: Array<{ url: URL; signal: AbortSignal }> = [];
    vi.stubGlobal("fetch", (url: URL, init: { signal: AbortSignal }) => {
        requests.push({ url, signal: init.signal });
        const answer = answers[Math.min(requests.length - 1, answers.length - 1)];
        return answer();
    });
    return requests;
}
const rows = (anomalies: DetectedAnomaly[]) => async () => ({ ok: true, json: async () => anomalies });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("loads events for the range and reports a full page as truncated", async () => {
    serve(rows([anomalyFixture()]), rows(Array.from({ length: 500 }, (_, i) => anomalyFixture({ id: `a${i}` }))));
    const { result, rerender } = renderHook(({ range }) => useAnomalyEvents(range), { initialProps: { range: day as typeof day | null } });
    expect(result.current.loading).toBe(true);
    await act(async () => { });
    expect(result.current).toMatchObject({ loading: false, error: null, truncated: false });
    expect(result.current.anomalies).toHaveLength(1);

    rerender({ range: later });
    await act(async () => { });
    expect(result.current.truncated).toBe(true);

    rerender({ range: null });
    expect(result.current).toMatchObject({ loading: false, anomalies: [] });
});

it("does not refetch for an equal range object", async () => {
    const requests = serve(rows([]));
    const { rerender } = renderHook(({ range }) => useAnomalyEvents(range), { initialProps: { range: { ...day } } });
    await act(async () => { });
    rerender({ range: { ...day } });
    await act(async () => { });
    expect(requests).toHaveLength(1);
});

it("ignores an obsolete response and reports errors", async () => {
    let resolve!: (value: unknown) => void;
    const requests = serve(() => new Promise((done) => { resolve = done; }), async () => ({ ok: false, status: 503 }));
    const { result, rerender } = renderHook(({ range }) => useAnomalyEvents(range), { initialProps: { range: day } });
    rerender({ range: later });
    await act(async () => { resolve({ ok: true, json: async () => [anomalyFixture()] }); });

    expect(requests[0].signal.aborted).toBe(true);
    expect(result.current).toMatchObject({ anomalies: [], error: "Anomalies could not load (503)." });
});
