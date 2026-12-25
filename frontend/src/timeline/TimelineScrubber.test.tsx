// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createReplaySession, updateReplaySession, seekReplaySession } from "../api/replay";
import { fetchAnomalies } from "../api/anomalies";
import { anomalyFixture, stationAnomaly } from "../anomalies/testFixtures";
import { fetchObservationWindow } from "../api/observations";
import { fetchTimeline } from "../api/timeline";
import { useReplayStore } from "../replay/replayStore";
import { requestStory } from "../api/qsoStories";
import { evidence, result, story } from "../stories/testFixtures";
import { TimelineScrubber } from "./TimelineScrubber";
import { observationFixture, ReplaySocketFixture, replayFixture, timelineFixture } from "./testFixtures";
vi.mock("../api/timeline", () => ({ fetchTimeline: vi.fn() }));
vi.mock("../api/qsoStories", async (original) => ({ ...await original<typeof import("../api/qsoStories")>(), requestStory: vi.fn() }));
vi.mock("../api/observations", () => ({ fetchObservationWindow: vi.fn() }));
vi.mock("../api/anomalies", async (original) => ({ ...await original<typeof import("../api/anomalies")>(), fetchAnomalies: vi.fn() }));
vi.mock("../api/replay", async (original) => {
    const actual = await original<typeof import("../api/replay")>();
    return { ...actual, createReplaySession: vi.fn(), seekReplaySession: vi.fn(), updateReplaySession: vi.fn() };
});
beforeEach(() => {
    ReplaySocketFixture.instances = [];
    vi.stubGlobal("WebSocket", ReplaySocketFixture);
    vi.mocked(updateReplaySession).mockImplementation(async (_, action, _signal, speed) => ({ ...replayFixture, state: action === "play" ? "playing" : "paused", speed: speed ?? 1 }));
    Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value: vi.fn(function (this: HTMLDialogElement) { this.setAttribute("open", ""); }) });
    Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value: vi.fn(function (this: HTMLDialogElement) { this.removeAttribute("open"); }) });
    vi.useFakeTimers();
    vi.mocked(fetchTimeline).mockResolvedValue(timelineFixture);
    vi.mocked(fetchObservationWindow).mockResolvedValue([]);
    vi.mocked(fetchAnomalies).mockResolvedValue([]);
    vi.mocked(createReplaySession).mockResolvedValue(replayFixture);
    vi.mocked(seekReplaySession).mockImplementation(async (_, position) => ({ ...replayFixture, position }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.resetAllMocks(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
async function mount() {
    await act(async () => { render(<TimelineScrubber />); });
}
describe("timeline scrubber", () => {
    it("places markers and density proportionally within the visible time window", async () => {
        const end = "2026-01-01T02:00:00Z";
        vi.mocked(fetchTimeline).mockResolvedValue({
            ...timelineFixture, end_time: end,
            events: [0, 1, 2].map((hour) => ({ ...timelineFixture.events[0], id: `peak-${hour}`, start_time: `2026-01-01T0${hour}:00:00Z` })),
        });
        await mount();
        const markers = document.querySelectorAll(".timeline__marker");
        expect(Array.from(markers, (marker) => Number(marker.getAttribute("x1")))).toEqual([0, 500, 1000]);
        const bar = document.querySelector(".timeline__density rect");
        expect(bar?.getAttribute("x")).toBe("0");
        expect(bar?.getAttribute("width")).toBe("500");
        expect(bar?.getAttribute("height")).toBe("100");
        fireEvent.click(screen.getAllByRole("button", { name: /Activity peak/ })[1]);
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(seekReplaySession).toHaveBeenLastCalledWith("session", "2026-01-01T01:00:00Z", expect.any(AbortSignal));
        expect(document.querySelector(".timeline__cursor")?.getAttribute("x1")).toBe("500");
    });
    it("round-trips zoom ranges and keeps replay selection independent of zoom", async () => {
        vi.mocked(fetchTimeline).mockImplementation(async (range) => ({ ...timelineFixture, ...(range ?? {}) }));
        await mount();
        await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Show less time" })); });
        const narrow = vi.mocked(fetchTimeline).mock.calls[1][0];
        expect(narrow?.start_time).toBe("2026-01-01T00:30:00.000000Z");
        expect(narrow?.end_time).toBe("2026-01-01T01:30:00.000000Z");
        await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Show more time" })); });
        expect(vi.mocked(fetchTimeline).mock.calls[2][0]).toEqual({ start_time: "2026-01-01T00:00:00.000000Z", end_time: "2026-01-01T02:00:00.000000Z" });
        expect(createReplaySession).not.toHaveBeenCalled();
        expect(seekReplaySession).not.toHaveBeenCalled();
    });
    it("offers visible beginning/end, play/pause and speed controls", async () => {
        await mount();
        fireEvent.click(screen.getByRole("button", { name: "Beginning" }));
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(seekReplaySession).toHaveBeenLastCalledWith("session", timelineFixture.start_time, expect.any(AbortSignal));
        await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Play" })); });
        expect(updateReplaySession).toHaveBeenCalledWith("session", "play", expect.any(AbortSignal), undefined);
        expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy();
        await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Pause" })); });
        await act(async () => { fireEvent.change(screen.getByRole("combobox", { name: "Speed" }), { target: { value: "3600" } }); });
        expect(updateReplaySession).toHaveBeenLastCalledWith("session", "speed", expect.any(AbortSignal), 3600);
        fireEvent.click(screen.getByRole("button", { name: "End" }));
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(seekReplaySession).toHaveBeenLastCalledWith("session", timelineFixture.end_time, expect.any(AbortSignal));
    });
    it("expands to a modal view and returns focus without losing the selected time", async () => {
        await mount();
        const expand = screen.getByRole("button", { name: "Expand timeline" });
        expand.focus();
        fireEvent.change(screen.getByRole("slider"), { target: { value: "5000" } });
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        fireEvent.click(expand);
        expect(screen.getByRole("dialog", { name: "Explore radio activity" })).toBeTruthy();
        expect(screen.getByRole("slider").getAttribute("aria-valuetext")).toContain("01:00");
        expect(document.body.style.overflow).toBe("hidden");
        fireEvent.click(screen.getByRole("button", { name: "Close full-screen timeline" }));
        expect(screen.queryByRole("dialog")).toBeNull();
        expect(document.activeElement).toBe(screen.getByRole("button", { name: "Expand timeline" }));
        expect(document.body.style.overflow).not.toBe("hidden");
        expect(createReplaySession).toHaveBeenCalledTimes(1);
    });
    it("closes the expanded view with Escape's cancel event", async () => {
        await mount();
        fireEvent.click(screen.getByRole("button", { name: "Expand timeline" }));
        fireEvent(screen.getByRole("dialog"), new Event("cancel", { cancelable: true }));
        expect(screen.queryByRole("dialog")).toBeNull();
    });
    it("explains time selection and labels the graph without opening details", async () => {
        await mount();
        expect(screen.getByLabelText("Time axis in UTC").querySelectorAll("time")).toHaveLength(5);
        expect(screen.getByText(/Then press Play to advance the timeline/)).toBeTruthy();
        expect(screen.getAllByText(/^Reports$/).length).toBeGreaterThan(0);
        expect(screen.getByText(/The globe shows live activity/)).toBeTruthy();
        fireEvent.click(screen.getByText("Report counts by time"));
        expect(screen.getByRole("table")).toBeTruthy();
    });
    it("switches the globe to replay after a seek and back with Return to live", async () => {
        vi.mocked(fetchObservationWindow).mockResolvedValue([observationFixture(1, "2025-12-31T23:55:00Z")]);
        await mount();
        fireEvent.click(screen.getByRole("button", { name: /Activity peak/ }));
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(useReplayStore.getState().mode).toBe("replay");
        expect(screen.getByText(/showing 1 report from the 15 minutes before the replay time/)).toBeTruthy();
        expect(screen.queryByText(/each step shows only the newest 500/)).toBeNull();
        act(() => useReplayStore.getState().applyFrame([], "2027-01-01T00:00:00Z", 3600, true));
        expect(screen.getByText(/each step shows only the newest 500\. Choose a slower speed to see them all\./)).toBeTruthy();
        fireEvent.click(screen.getByRole("button", { name: "Return to live" }));
        expect(useReplayStore.getState().mode).toBe("live");
        expect(screen.getByText(/The globe shows live activity/)).toBeTruthy();
        expect(screen.getByText("Choose a time to enable Play.")).toBeTruthy();
    });
    it("reports buffering while a playing replay reconnects and shows load failures", async () => {
        vi.mocked(fetchObservationWindow).mockRejectedValue(new Error("offline"));
        await mount();
        fireEvent.click(screen.getByRole("button", { name: /Activity peak/ }));
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(screen.getByRole("alert").textContent).toContain("could not load");
        await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Play" })); });
        act(() => ReplaySocketFixture.instances[0].close());
        expect(screen.getByText("Buffering: reconnecting to replay…")).toBeTruthy();
    });
    it("marks anomalies by bucket and opens details that can start replay", async () => {
        const opening = anomalyFixture({ id: "o", bucket_start: "2026-01-01T01:00:00Z", bucket_end: "2026-01-01T02:00:00Z" });
        const station = { ...stationAnomaly("s", "K1ABC"), bucket_start: opening.bucket_start, bucket_end: opening.bucket_end };
        const early = anomalyFixture({ id: "e", severity: "info" });
        vi.mocked(fetchAnomalies).mockResolvedValue([station, opening, early]);
        await mount();

        expect(vi.mocked(fetchAnomalies).mock.calls[0][0]).toEqual({ start_time: timelineFixture.start_time, end_time: timelineFixture.end_time });
        expect(screen.getByText("3 anomalies in this range.")).toBeTruthy();
        const lane = screen.getByLabelText("Anomalies by time");
        const markers = lane.querySelectorAll("button");
        expect(markers).toHaveLength(2);
        // 32 slots until measured: 01:00 is just under halfway, so slot 15 (center 48.4375%).
        expect((markers[1] as HTMLElement).style.left).toBe("48.4375%");
        const marker = screen.getByRole("button", { name: "2 anomalies, Jan 1, 2026, 01:00:00 to Jan 1, 2026, 02:00:00 UTC. Most severe: Major, 10m FT8" });
        fireEvent.click(marker);
        expect(marker.getAttribute("aria-expanded")).toBe("true");
        const dialog = screen.getByRole("dialog", { name: "2 anomalies · Jan 1, 01:00 – Jan 1, 02:00 UTC" });
        expect(dialog.textContent).toContain("K1ABC (receiving)");
        fireEvent.click(screen.getByRole("button", { name: "Replay from this time" }));
        expect(screen.queryByRole("dialog")).toBeNull();
        expect(document.activeElement).toBe(marker);
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(seekReplaySession).toHaveBeenCalledWith("session", "2026-01-01T01:00:00Z", expect.any(AbortSignal));
        expect(marker.getAttribute("aria-current")).toBe("true");
    });
    it("explains an event in a story whose evidence can start replay", async () => {
        const opening = anomalyFixture({ id: "o", bucket_start: "2026-01-01T01:00:00Z", bucket_end: "2026-01-01T02:00:00Z" });
        vi.mocked(fetchAnomalies).mockResolvedValue([opening]);
        const item = evidence("ev_band", "10m FT8 had 900 reports.");
        item.detail!.window_start = "2026-01-01T01:00:00Z";
        vi.mocked(requestStory).mockResolvedValue(result({ story: story({ evidence: [item], sections: [] }) }));
        await mount();
        const marker = screen.getByLabelText("Anomalies by time").querySelector("button")!;
        fireEvent.click(marker);
        fireEvent.click(screen.getByRole("button", { name: "Explain this: 10m FT8" }));
        await act(async () => {
            await import("../stories/StoryPanel");
            await vi.advanceTimersByTimeAsync(0);
        });
        expect(requestStory).toHaveBeenCalledWith({ anomaly_id: "o" }, false, expect.any(AbortSignal));
        expect(screen.getByRole("dialog", { name: "Story: 10m FT8" })).toBeTruthy();

        fireEvent.click(screen.getByRole("button", { name: /^110m FT8 had 900 reports/ }));
        fireEvent.click(screen.getByRole("button", { name: "Replay from 2026-01-01 01:00 UTC" }));
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(seekReplaySession).toHaveBeenCalledWith("session", "2026-01-01T01:00:00Z", expect.any(AbortSignal));

        fireEvent.click(screen.getByRole("button", { name: "Close" }));
        expect(screen.queryByRole("dialog", { name: "Story: 10m FT8" })).toBeNull();
        expect(document.activeElement).toBe(marker);
    });
    it("merges markers that would overlap on a narrow lane", async () => {
        let resize!: ResizeObserverCallback;
        vi.stubGlobal("ResizeObserver", class { constructor(callback: ResizeObserverCallback) { resize = callback; } observe() { } disconnect() { } });
        vi.mocked(fetchAnomalies).mockResolvedValue([anomalyFixture({ id: "e" }), anomalyFixture({ id: "o", bucket_start: "2026-01-01T01:00:00Z", bucket_end: "2026-01-01T02:00:00Z" })]);
        await mount();
        expect(screen.getByLabelText("Anomalies by time").querySelectorAll("button")).toHaveLength(2);
        act(() => resize([{ contentRect: { width: 40 } } as ResizeObserverEntry], {} as ResizeObserver));
        const markers = screen.getByLabelText("Anomalies by time").querySelectorAll("button");
        expect(markers).toHaveLength(1);
        expect(markers[0].getAttribute("aria-label")).toMatch(/^2 anomalies, Jan 1, 2026, 00:00:00 to Jan 1, 2026, 02:00:00 UTC/);
    });
    it("explains truncated and failed anomaly loads", async () => {
        vi.mocked(fetchAnomalies).mockResolvedValueOnce(Array.from({ length: 500 }, (_, i) => anomalyFixture({ id: `a${i}` })));
        await mount();
        expect(screen.getByText(/Showing the newest 500; show less time to see all/)).toBeTruthy();
        vi.mocked(fetchAnomalies).mockRejectedValueOnce(new Error("Anomalies could not load (503)."));
        await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Show less time" })); });
        expect(screen.getByRole("alert").textContent).toContain("503");
    });
    it("renders density, accessible timestamps, and marker actions", async () => {
        await mount();
        expect(screen.getByRole("slider", { name: "Choose a replay time" })).toBeTruthy();
        expect(screen.getByText(/4 reports in this interval/)).toBeTruthy();
        expect(screen.getByRole("button", { name: /Activity peak/ })).toBeTruthy();
    });
    it("debounces scrubbing and sends a precise terminal seek to a paused session", async () => {
        await mount();
        fireEvent.change(screen.getByRole("slider"), { target: { value: "5000" } });
        fireEvent.change(screen.getByRole("slider"), { target: { value: "10000" } });
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(createReplaySession).toHaveBeenCalledTimes(1);
        expect(seekReplaySession).toHaveBeenCalledTimes(1);
        expect(seekReplaySession).toHaveBeenCalledWith("session", timelineFixture.end_time, expect.any(AbortSignal));
    });
    it("zooming fetches a narrower range without seeking replay", async () => {
        await mount();
        await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Show less time" })); });
        expect(fetchTimeline).toHaveBeenCalledTimes(2);
        expect(vi.mocked(fetchTimeline).mock.calls[1][0]?.end_time).not.toBe(timelineFixture.end_time);
        expect(seekReplaySession).not.toHaveBeenCalled();
    });
    it("marker selection seeks and creation failures remain actionable", async () => {
        vi.mocked(createReplaySession).mockRejectedValueOnce(new Error("Backend unavailable"));
        await mount();
        fireEvent.click(screen.getByRole("button", { name: /Activity peak/ }));
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(screen.getByRole("alert").textContent).toContain("Backend unavailable");
        fireEvent.click(screen.getByRole("button", { name: "Retry seek" }));
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(seekReplaySession).toHaveBeenCalledTimes(1);
    });
    it("shows empty history and request errors without rendering a slider", async () => {
        vi.mocked(fetchTimeline).mockResolvedValueOnce({ ...timelineFixture, history: { start_time: null, end_time: null }, start_time: null, end_time: null, buckets: [], events: [] });
        await mount();
        expect(screen.queryByRole("slider")).toBeNull();
        expect(screen.getByText(/No historical observations/)).toBeTruthy();
        vi.mocked(fetchTimeline).mockRejectedValueOnce(new Error("Timeline unavailable"));
        await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Refresh timeline" })); });
        expect(screen.getByRole("alert").textContent).toContain("Timeline unavailable");
    });
});
