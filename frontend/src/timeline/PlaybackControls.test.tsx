// @vitest-environment jsdom
// Playback controls in the timeline: when each control is available, what it
// sends, and how the replay stream moves the selected time.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createReplaySession, seekReplaySession, updateReplaySession, type ReplaySession } from "../api/replay";
import { fetchAnomalies } from "../api/anomalies";
import { fetchObservationWindow } from "../api/observations";
import { fetchTimeline } from "../api/timeline";
import { formatTimelineTime } from "./presentation";
import { TimelineScrubber } from "./TimelineScrubber";
import { ReplaySocketFixture, replayFixture, timelineFixture } from "./testFixtures";

vi.mock("../api/timeline", () => ({ fetchTimeline: vi.fn() }));
vi.mock("../api/observations", () => ({ fetchObservationWindow: vi.fn() }));
vi.mock("../api/anomalies", async (original) => ({ ...await original<typeof import("../api/anomalies")>(), fetchAnomalies: vi.fn() }));
vi.mock("../api/replay", async (original) => {
    const actual = await original<typeof import("../api/replay")>();
    return { ...actual, createReplaySession: vi.fn(), seekReplaySession: vi.fn(), updateReplaySession: vi.fn() };
});

beforeEach(() => {
    ReplaySocketFixture.instances = [];
    ReplaySocketFixture.autoOpen = true;
    vi.stubGlobal("WebSocket", ReplaySocketFixture);
    vi.useFakeTimers();
    vi.mocked(fetchTimeline).mockResolvedValue(timelineFixture);
    vi.mocked(fetchObservationWindow).mockResolvedValue([]);
    vi.mocked(fetchAnomalies).mockResolvedValue([]);
    vi.mocked(createReplaySession).mockResolvedValue(replayFixture);
    vi.mocked(seekReplaySession).mockImplementation(async (_, position) => ({ ...replayFixture, position }));
    vi.mocked(updateReplaySession).mockImplementation(async (_, action, _signal, speed) => ({
        ...replayFixture, state: action === "play" ? "playing" : "paused", speed: speed ?? 1,
    }));
});

afterEach(() => {
    cleanup();
    ReplaySocketFixture.autoOpen = true;
    vi.useRealTimers();
    vi.resetAllMocks();
    vi.unstubAllGlobals();
});

const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const speed = () => screen.getByRole("combobox", { name: "Speed" }) as HTMLSelectElement;
const slider = () => screen.getByRole("slider") as HTMLInputElement;

/** Mount the timeline and seek to the beginning so a replay session exists. */
async function mountWithReplay() {
    await act(async () => { render(<TimelineScrubber />); });
    fireEvent.click(button("Beginning"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
}

function sendFrame(frame: Partial<ReplaySession> & { observations?: unknown[] }) {
    act(() => ReplaySocketFixture.instances.at(-1)?.onmessage?.({
        data: JSON.stringify({ session_id: "session", state: "playing", observations: [], ...frame }),
    }));
}

function deferred<T>() {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>((done) => { resolve = done; });
    return { promise, resolve };
}

it("enables Play and speed only once a replay time is chosen", async () => {
    await act(async () => { render(<TimelineScrubber />); });

    expect(button("Play").disabled).toBe(true);
    expect(speed().disabled).toBe(true);
    expect(screen.getByText("Choose a time to enable Play.")).toBeTruthy();

    fireEvent.click(button("Beginning"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });

    expect(button("Play").disabled).toBe(false);
    expect(speed().disabled).toBe(false);
    expect(screen.getByText(`Replay time set to ${formatTimelineTime(replayFixture.start_time)} UTC`)).toBeTruthy();
});

it("keeps Play disabled until the replay stream connects", async () => {
    ReplaySocketFixture.autoOpen = false;
    await mountWithReplay();

    expect(button("Play").disabled).toBe(true);
    expect(screen.getByText("Connecting replay… Play will be available when connected.")).toBeTruthy();

    act(() => ReplaySocketFixture.instances[0].onopen?.());

    expect(button("Play").disabled).toBe(false);
    expect(screen.queryByText(/Connecting replay/)).toBeNull();
});

it("disables playback controls while a seek is in flight", async () => {
    await mountWithReplay();
    const seek = deferred<ReplaySession>();
    vi.mocked(seekReplaySession).mockReturnValueOnce(seek.promise);

    fireEvent.change(slider(), { target: { value: "5000" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });

    expect(screen.getByText("Setting replay time…")).toBeTruthy();
    expect(button("Play").disabled).toBe(true);
    expect(speed().disabled).toBe(true);
    expect(button("Return to live").disabled).toBe(true);

    await act(async () => { seek.resolve({ ...replayFixture, position: "2026-01-01T01:00:00Z" }); });

    expect(button("Play").disabled).toBe(false);
    expect(screen.getByText(`Replay time set to ${formatTimelineTime("2026-01-01T01:00:00Z")} UTC`)).toBeTruthy();
});

it("locks the controls while a play request is in flight, then offers Pause", async () => {
    await mountWithReplay();
    const play = deferred<ReplaySession>();
    vi.mocked(updateReplaySession).mockReturnValueOnce(play.promise);

    await act(async () => { fireEvent.click(button("Play")); });

    expect(updateReplaySession).toHaveBeenCalledTimes(1);
    // Play stays focusable (a disabled button would drop keyboard focus) but is marked busy.
    expect(button("Play").disabled).toBe(false);
    expect(button("Play").getAttribute("aria-disabled")).toBe("true");
    expect(button("Beginning").disabled).toBe(true);
    expect(button("End").disabled).toBe(true);
    expect(speed().disabled).toBe(true);
    expect(button("Return to live").disabled).toBe(true);

    // A second press while the first is pending sends nothing.
    fireEvent.click(button("Play"));
    expect(updateReplaySession).toHaveBeenCalledTimes(1);

    await act(async () => { play.resolve({ ...replayFixture, state: "playing" }); });

    expect(button("Pause").disabled).toBe(false);
    expect(button("Pause").hasAttribute("aria-disabled")).toBe(false);
    expect(button("Beginning").disabled).toBe(false);
});

it("explains a failed play request and leaves Play available to retry", async () => {
    await mountWithReplay();
    vi.mocked(updateReplaySession).mockRejectedValueOnce(new Error("Replay request failed (503). Try seeking again."));

    await act(async () => { fireEvent.click(button("Play")); });

    expect(screen.getByRole("alert").textContent).toContain("Replay request failed (503).");
    expect(button("Play").disabled).toBe(false);

    await act(async () => { fireEvent.click(button("Play")); });

    expect(button("Pause")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
});

it("moves the selected time, cursor and slider with each streamed frame", async () => {
    await mountWithReplay();
    await act(async () => { fireEvent.click(button("Play")); });

    sendFrame({ position: "2026-01-01T00:30:00Z" });

    expect(screen.getByText(`Playing ${formatTimelineTime("2026-01-01T00:30:00Z")} UTC`)).toBeTruthy();
    // The fixture's range ends 1 µs after 02:00, so positions sit a hair below a quarter.
    expect(Number(slider().value)).toBeCloseTo(2500, -1);
    expect(Number(document.querySelector(".timeline__cursor")?.getAttribute("x1"))).toBeCloseTo(250, 0);

    sendFrame({ position: "2026-01-01T01:00:00Z" });

    expect(Number(slider().value)).toBeCloseTo(5000, -1);
    expect(slider().getAttribute("aria-valuetext")).toBe(`${formatTimelineTime("2026-01-01T01:00:00Z")} UTC`);
});

it("ignores frames from another session or outside the replay range", async () => {
    await mountWithReplay();
    await act(async () => { fireEvent.click(button("Play")); });

    sendFrame({ session_id: "other", position: "2026-01-01T00:30:00Z" });
    sendFrame({ position: "2026-01-02T00:00:00Z" });
    act(() => ReplaySocketFixture.instances[0].onmessage?.({ data: "not json" }));

    expect(Number(slider().value)).toBe(0);
    expect(button("Pause")).toBeTruthy();
});

it("disables Play at the end of history", async () => {
    await mountWithReplay();
    await act(async () => { fireEvent.click(button("Play")); });

    sendFrame({ position: replayFixture.end_time, state: "completed" });

    expect(button("Play").disabled).toBe(true);
    expect(screen.getByText(/· end of history$/)).toBeTruthy();

    // Seeking back makes Play available again.
    fireEvent.click(button("Beginning"));
    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    expect(button("Play").disabled).toBe(false);
});

it("shows the speed the server confirmed", async () => {
    await mountWithReplay();
    expect(speed().value).toBe("1");

    await act(async () => { fireEvent.change(speed(), { target: { value: "60" } }); });

    expect(updateReplaySession).toHaveBeenLastCalledWith("session", "speed", expect.any(AbortSignal), 60);
    expect(speed().value).toBe("60");

    vi.mocked(updateReplaySession).mockResolvedValueOnce({ ...replayFixture, speed: 1 });
    await act(async () => { fireEvent.change(speed(), { target: { value: "3600" } }); });

    // The server's answer wins over the option the user picked.
    expect(speed().value).toBe("1");
});

it("reports a lost stream while paused without calling it buffering", async () => {
    await mountWithReplay();

    act(() => ReplaySocketFixture.instances[0].close());

    expect(screen.getByText("Connecting replay… Play will be available when connected.")).toBeTruthy();
    expect(screen.queryByText(/Buffering/)).toBeNull();
    expect(button("Play").disabled).toBe(true);

    // The hook reconnects after a second.
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(button("Play").disabled).toBe(false);
});
