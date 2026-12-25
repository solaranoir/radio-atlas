// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createReplaySession, updateReplaySession, ReplayRequestError, seekReplaySession, type ReplaySession } from "../api/replay";
import { fetchObservationWindow } from "../api/observations";
import { fetchTimeline, type TimelineResponse } from "../api/timeline";
import { useReplayStore } from "../replay/replayStore";
import { observationFixture, ReplaySocketFixture, replayFixture, timelineFixture } from "./testFixtures";
import { MAX_RECONNECT_DELAY_MS, useTimeline } from "./useTimeline";
vi.mock("../api/timeline", () => ({ fetchTimeline: vi.fn() }));
vi.mock("../api/observations", () => ({ fetchObservationWindow: vi.fn() }));
vi.mock("../api/replay", async (original) => {
    const actual = await original<typeof import("../api/replay")>();
    return { ...actual, createReplaySession: vi.fn(), seekReplaySession: vi.fn(), updateReplaySession: vi.fn() };
});
beforeEach(() => {
    ReplaySocketFixture.instances = [];
    ReplaySocketFixture.autoOpen = true;
    vi.stubGlobal("WebSocket", ReplaySocketFixture);
    vi.mocked(updateReplaySession).mockImplementation(async (_, action, _signal, speed) => ({ ...replayFixture, state: action === "play" ? "playing" : "paused", speed: speed ?? 1 }));
    vi.useFakeTimers();
    vi.mocked(fetchTimeline).mockResolvedValue(timelineFixture);
    vi.mocked(fetchObservationWindow).mockResolvedValue([]);
    vi.mocked(createReplaySession).mockResolvedValue(replayFixture);
    vi.mocked(seekReplaySession).mockImplementation(async (_, position) => ({ ...replayFixture, position }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.resetAllMocks(); vi.unstubAllGlobals(); });
it("ignores an obsolete timeline response after zoom", async () => {
    let resolve!: (value: TimelineResponse) => void;
    vi.mocked(fetchTimeline).mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    const { result } = renderHook(useTimeline);
    const next = { start_time: "2026-01-01T01:00:00Z", end_time: timelineFixture.end_time! };
    await act(async () => { result.current.changeRange(next); });
    await act(async () => { resolve({ ...timelineFixture, events: [] }); });
    expect(result.current.data?.events).toHaveLength(1);
    expect(vi.mocked(fetchTimeline).mock.calls[0][1].aborted).toBe(true);
});
it("serializes in-flight seeks and applies the latest queued target", async () => {
    let resolve!: (value: ReplaySession) => void;
    vi.mocked(seekReplaySession).mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    act(() => result.current.seek("2026-01-01T00:30:00Z"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    act(() => result.current.seek("2026-01-01T01:00:00Z"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    expect(seekReplaySession).toHaveBeenCalledTimes(1);
    await act(async () => { resolve({ ...replayFixture, position: "2026-01-01T00:30:00Z" }); });
    expect(seekReplaySession).toHaveBeenCalledTimes(2);
    expect(result.current.replay?.position).toBe("2026-01-01T01:00:00Z");
});
it("recreates an expired session once and retries the same seek", async () => {
    vi.mocked(seekReplaySession).mockRejectedValueOnce(new ReplayRequestError(404));
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    act(() => result.current.seek("2026-01-01T00:30:00Z"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    expect(createReplaySession).toHaveBeenCalledTimes(2);
    expect(seekReplaySession).toHaveBeenCalledTimes(2);
    expect(result.current.seekError).toBeNull();
});
it("loads marker continuation with unchanged query bounds", async () => {
    vi.mocked(fetchTimeline).mockResolvedValueOnce({ ...timelineFixture, next_event_cursor: "next" });
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    await act(async () => { await result.current.moreMarkers(); });
    expect(vi.mocked(fetchTimeline).mock.calls[1][2]).toBe("next");
    expect(result.current.data?.events).toHaveLength(2);
});
it("cancels pending seeks when unmounted", async () => {
    const { result, unmount } = renderHook(useTimeline);
    await act(async () => { });
    act(() => result.current.seek("2026-01-01T00:30:00Z"));
    unmount();
    await vi.advanceTimersByTimeAsync(500);
    expect(createReplaySession).not.toHaveBeenCalled();
});
it("tracks replay clock frames and reconnects after losing the stream", async () => {
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    act(() => result.current.seek("2026-01-01T00:30:00Z"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    const socket = ReplaySocketFixture.instances[0];
    await act(async () => { await result.current.control("play"); });
    act(() => socket.onmessage?.({ data: JSON.stringify({ session_id: "session", position: "2026-01-01T00:31:00Z", state: "playing" }) }));
    expect(result.current.position).toBe("2026-01-01T00:31:00Z");
    act(() => socket.onmessage?.({ data: "invalid" }));
    expect(result.current.position).toBe("2026-01-01T00:31:00Z");
    act(() => socket.close());
    expect(result.current.streamConnected).toBe(false);
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(ReplaySocketFixture.instances).toHaveLength(2);
    expect(result.current.streamConnected).toBe(true);
});
it("asks for a fresh seek instead of reconnecting when the server expires the session", async () => {
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    act(() => result.current.seek("2026-01-01T00:30:00Z"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    const socket = ReplaySocketFixture.instances[0];
    act(() => socket.close(1008));
    expect(result.current.streamConnected).toBe(false);
    expect(result.current.seekError).toBe("Replay expired. Choose a time to reconnect.");
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(ReplaySocketFixture.instances).toHaveLength(1);
});
it("keeps the newest seek queued when an earlier request fails", async () => {
    let reject!: (value: Error) => void;
    vi.mocked(seekReplaySession).mockReturnValueOnce(new Promise((_, fail) => { reject = fail; }));
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    act(() => result.current.seek("2026-01-01T00:30:00Z"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    act(() => result.current.seek("2026-01-01T01:00:00Z"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); reject(new Error("Transient error")); });
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    expect(result.current.replay?.position).toBe("2026-01-01T01:00:00Z");
});
it("ignores out-of-history seeks and reports marker continuation failures", async () => {
    vi.mocked(fetchTimeline).mockResolvedValueOnce({ ...timelineFixture, next_event_cursor: "next" });
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    act(() => result.current.seek("2020-01-01T00:00:00Z"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    expect(createReplaySession).not.toHaveBeenCalled();
    vi.mocked(fetchTimeline).mockRejectedValueOnce(new Error("Timeline request failed (409)"));
    await act(async () => { await result.current.moreMarkers(); });
    expect(result.current.markerError).toContain("409");
    expect(result.current.markersLoading).toBe(false);
});
it("aborts marker continuation and ignores its response when zoom changes", async () => {
    let resolve!: (value: TimelineResponse) => void;
    vi.mocked(fetchTimeline).mockResolvedValueOnce({ ...timelineFixture, next_event_cursor: "next" });
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    vi.mocked(fetchTimeline).mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    act(() => { void result.current.moreMarkers(); });
    const signal = vi.mocked(fetchTimeline).mock.calls[1][1];
    await act(async () => { result.current.changeRange(null); });
    await act(async () => { resolve(timelineFixture); });
    expect(signal.aborted).toBe(true);
    expect(result.current.data?.events).toHaveLength(1);
    expect(result.current.markersLoading).toBe(false);
});
async function seekTo(result: { current: ReturnType<typeof useTimeline> }, position: string) {
    act(() => result.current.seek(position));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
}
function frame(position: string, observations: unknown[], state = "playing", truncated = false) {
    return { data: JSON.stringify({ type: "observations", session_id: "session", position, state, observations, truncated }) };
}
it("loads reports from the trailing window before a confirmed seek", async () => {
    vi.mocked(fetchObservationWindow).mockResolvedValue([observationFixture(2, "2026-01-01T00:29:00Z"), observationFixture(1, "2026-01-01T00:20:00Z")]);
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    expect(useReplayStore.getState().mode).toBe("live");
    await seekTo(result, "2026-01-01T00:30:00Z");
    expect(vi.mocked(fetchObservationWindow).mock.calls[0][0]).toEqual({ start_time: "2026-01-01T00:15:00.000000Z", end_time: "2026-01-01T00:30:00Z" });
    const view = useReplayStore.getState();
    expect(view.mode).toBe("replay");
    expect(view.loading).toBe(false);
    expect(view.observations.map((o) => o.id)).toEqual([1, 2]);
});
it("adds stream frame reports to the globe buffer and drops stale ones", async () => {
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    await seekTo(result, "2026-01-01T00:30:00Z");
    const socket = ReplaySocketFixture.instances[0];
    await act(async () => { await result.current.control("play"); });
    act(() => socket.onmessage?.(frame("2026-01-01T00:31:00Z", [observationFixture(5, "2026-01-01T00:30:30Z")])));
    act(() => socket.onmessage?.(frame("2026-01-01T00:50:00Z", [observationFixture(6, "2026-01-01T00:49:00Z")])));
    const view = useReplayStore.getState();
    expect(view.position).toBe("2026-01-01T00:50:00Z");
    expect(view.observations.map((o) => o.id)).toEqual([6]);
    expect(result.current.position).toBe("2026-01-01T00:50:00Z");
});
it("records when the server cut a frame to its newest reports", async () => {
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    await seekTo(result, "2026-01-01T00:30:00Z");
    const socket = ReplaySocketFixture.instances[0];
    await act(async () => { await result.current.control("play"); });
    act(() => socket.onmessage?.(frame("2026-01-01T01:30:00Z", [observationFixture(5, "2026-01-01T01:29:59Z")], "playing", true)));
    expect(useReplayStore.getState().sampled).toBe(true);
    act(() => socket.onmessage?.(frame("2026-01-01T01:31:00Z", [observationFixture(6, "2026-01-01T01:30:30Z")])));
    expect(useReplayStore.getState().sampled).toBe(false);
});
it("ignores frame reports while a newer seek is pending", async () => {
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    await seekTo(result, "2026-01-01T00:30:00Z");
    const socket = ReplaySocketFixture.instances[0];
    act(() => result.current.seek("2026-01-01T01:30:00Z"));
    act(() => socket.onmessage?.(frame("2026-01-01T00:31:00Z", [observationFixture(5, "2026-01-01T00:30:30Z")])));
    expect(useReplayStore.getState().observations).toEqual([]);
});
it("keeps frame reports during a speed change but holds the clock", async () => {
    let resolve!: (value: ReplaySession) => void;
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    await seekTo(result, "2026-01-01T00:30:00Z");
    const socket = ReplaySocketFixture.instances[0];
    vi.mocked(updateReplaySession).mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    act(() => { void result.current.control("speed", 60); });
    act(() => socket.onmessage?.(frame("2026-01-01T00:31:00Z", [observationFixture(5, "2026-01-01T00:30:30Z")])));
    expect(useReplayStore.getState().observations.map((o) => o.id)).toEqual([5]);
    expect(result.current.position).toBe("2026-01-01T00:30:00Z");
    await act(async () => { resolve({ ...replayFixture, position: "2026-01-01T00:31:00Z", speed: 60 }); });
});
it("backs off reconnects up to the cap and resets after connecting", async () => {
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    await seekTo(result, "2026-01-01T00:30:00Z");
    const waitForReconnect = async () => {
        const count = ReplaySocketFixture.instances.length;
        act(() => ReplaySocketFixture.instances[count - 1].close());
        let waited = 0;
        while (ReplaySocketFixture.instances.length === count) {
            await act(async () => { await vi.advanceTimersByTimeAsync(500); });
            waited += 500;
        }
        return waited;
    };
    ReplaySocketFixture.autoOpen = false;
    const delays: number[] = [];
    for (let attempt = 0; attempt < 6; attempt += 1)
        delays.push(await waitForReconnect());
    expect(delays).toEqual([1000, 2000, 4000, 8000, MAX_RECONNECT_DELAY_MS, MAX_RECONNECT_DELAY_MS]);
    expect(result.current.streamConnected).toBe(false);
    ReplaySocketFixture.autoOpen = true;
    expect(await waitForReconnect()).toBe(MAX_RECONNECT_DELAY_MS);
    expect(result.current.streamConnected).toBe(true);
    expect(await waitForReconnect()).toBe(1000);
});
it("returns to live and closes the replay stream", async () => {
    vi.mocked(fetchObservationWindow).mockResolvedValue([observationFixture(1, "2026-01-01T00:20:00Z")]);
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    await seekTo(result, "2026-01-01T00:30:00Z");
    const socket = ReplaySocketFixture.instances[0];
    const close = vi.spyOn(socket, "close");
    act(() => result.current.goLive());
    expect(close).toHaveBeenCalled();
    expect(result.current.replay).toBeNull();
    expect(useReplayStore.getState()).toMatchObject({ mode: "live", observations: [] });
    await seekTo(result, "2026-01-01T01:00:00Z");
    expect(createReplaySession).toHaveBeenCalledTimes(2);
});
it("does not leave replay while a seek is pending, and resets on unmount", async () => {
    const { result, unmount } = renderHook(useTimeline);
    await act(async () => { });
    await seekTo(result, "2026-01-01T00:30:00Z");
    act(() => result.current.seek("2026-01-01T01:00:00Z"));
    act(() => result.current.goLive());
    expect(useReplayStore.getState().mode).toBe("replay");
    unmount();
    expect(useReplayStore.getState().mode).toBe("live");
});
it("reports a failed pre-seek load without blocking replay", async () => {
    vi.mocked(fetchObservationWindow).mockRejectedValue(new Error("offline"));
    const { result } = renderHook(useTimeline);
    await act(async () => { });
    await seekTo(result, "2026-01-01T00:30:00Z");
    expect(useReplayStore.getState()).toMatchObject({ mode: "replay", loading: false });
    expect(useReplayStore.getState().error).toContain("could not load");
    expect(result.current.replay?.position).toBe("2026-01-01T00:30:00Z");
});
