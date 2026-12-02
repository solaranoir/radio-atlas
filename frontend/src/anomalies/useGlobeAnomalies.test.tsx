// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fetchAnomalies, fetchStation } from "../api/anomalies";
import { observationFixture } from "../timeline/testFixtures";
import { anomalyFixture, stationAnomaly } from "./testFixtures";
import { globeAnomalyWindow, stationMarkers, useGlobeAnomalies } from "./useGlobeAnomalies";

vi.mock("../api/anomalies", async (original) => ({ ...await original<typeof import("../api/anomalies")>(), fetchAnomalies: vi.fn(), fetchStation: vi.fn() }));

beforeEach(() => {
    vi.mocked(fetchAnomalies).mockResolvedValue([]);
    vi.mocked(fetchStation).mockResolvedValue(null);
});
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.useRealTimers(); });

it("queries the replay hour, or the last two hours rounded when live", () => {
    expect(globeAnomalyWindow("replay", "2026-01-01T05:42:10.123456Z", new Date())).toEqual({ start_time: "2026-01-01T05:00:00.000Z", end_time: "2026-01-01T05:00:00.000Z" });
    expect(globeAnomalyWindow("live", null, new Date("2026-12-02T10:07:30Z"))).toEqual({ start_time: "2026-12-02T08:05:00.000Z", end_time: "2026-12-02T10:05:00.000Z" });
    expect(globeAnomalyWindow("replay", null, new Date("2026-12-02T10:07:30Z")).end_time).toBe("2026-12-02T10:05:00.000Z");
});

it("places only station events with a known location, colored by severity", () => {
    const markers = stationMarkers([anomalyFixture(), stationAnomaly("s1", "k1abc", "critical"), stationAnomaly("s2", "N0NE")], new Map([["K1ABC", { latitude: 42, longitude: -71 }]]));

    expect(markers).toEqual([{ id: "s1", location: { latitude: 42, longitude: -71 }, severity: 1, color: 0xfb7185 }]);
});

it("shows events active at the replay time and locates stations", async () => {
    const earlier = anomalyFixture({ id: "earlier", bucket_start: "2026-01-01T04:00:00Z", bucket_end: "2026-01-01T05:00:00Z" });
    const now = anomalyFixture({ id: "now", severity: "minor", bucket_start: "2026-01-01T05:00:00Z", bucket_end: "2026-01-01T06:00:00Z" });
    const onGlobe = { ...stationAnomaly("k1", "K1ABC", "critical"), bucket_start: now.bucket_start, bucket_end: now.bucket_end };
    const elsewhere = { ...stationAnomaly("w2", "W2XYZ"), bucket_start: now.bucket_start, bucket_end: now.bucket_end };
    vi.mocked(fetchAnomalies).mockResolvedValue([earlier, now, onGlobe, elsewhere]);
    vi.mocked(fetchStation).mockResolvedValue({ callsign: "W2XYZ", grid_square: "FN31", latitude: null, longitude: null });
    const reports = [{ ...observationFixture(1, "2026-01-01T05:20:00Z"), receiver_callsign: "K1ABC", receiver_grid: "FN42" }];

    const { result } = renderHook(() => useGlobeAnomalies("replay", "2026-01-01T05:30:00Z", reports));
    await act(async () => { });
    await act(async () => { });

    expect(result.current.active.map((a) => a.id)).toEqual(["k1", "now", "w2"]);
    expect(result.current.heading).toBe("Anomalies at Jan 1, 05:30 UTC");
    expect(result.current.markers.map((m) => m.id)).toEqual(["k1", "w2"]);
    expect(fetchStation).toHaveBeenCalledTimes(1);
    expect(vi.mocked(fetchStation).mock.calls[0][0]).toBe("W2XYZ");
    expect(result.current.unplaced).toBe(0);
});

it("lists recent events when live and counts stations it cannot place", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
    vi.setSystemTime(new Date("2026-12-02T10:07:30Z"));
    vi.mocked(fetchAnomalies).mockResolvedValue([stationAnomaly("x", "N0NE"), anomalyFixture()]);
    vi.mocked(fetchStation).mockRejectedValue(new Error("offline"));

    const { result } = renderHook(() => useGlobeAnomalies("live", null, []));
    await act(async () => { });
    await act(async () => { });

    expect(result.current.heading).toBe("Anomalies, last 2 hours");
    expect(result.current.active).toHaveLength(2);
    expect(result.current.unplaced).toBe(1);
    vi.setSystemTime(new Date("2026-12-02T10:12:30Z"));
    await act(async () => { vi.advanceTimersByTime(60_000); });
    expect(vi.mocked(fetchAnomalies).mock.calls.at(-1)?.[0].end_time).toBe("2026-12-02T10:10:00.000Z");
});
