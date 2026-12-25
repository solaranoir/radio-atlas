import { afterEach, expect, it } from "vitest";
import { observationFixture } from "../timeline/testFixtures";
import { useReplayStore } from "./replayStore";

afterEach(() => useReplayStore.getState().exitToLive());

it("ignores frames outside replay", () => {
    useReplayStore.getState().applyFrame([observationFixture(1, "2026-01-01T00:00:00Z")], "2026-01-01T00:00:00Z", 1);

    expect(useReplayStore.getState()).toMatchObject({ mode: "live", observations: [], position: null });
});

it("never moves the replay view backwards when a late frame arrives", () => {
    const store = useReplayStore.getState();
    store.enter("2026-01-01T00:30:00Z");
    store.applyFrame([observationFixture(2, "2026-01-01T00:59:00Z")], "2026-01-01T01:00:00Z", 1);
    // The pre-seek load lands after playback has advanced.
    store.applyFrame([observationFixture(1, "2026-01-01T00:29:00Z")], "2026-01-01T00:30:00Z", 1);
    store.finishLoading();

    expect(useReplayStore.getState()).toMatchObject({ mode: "replay", position: "2026-01-01T01:00:00Z", loading: false, error: null });
    expect(useReplayStore.getState().observations.map((o) => o.id)).toEqual([2]);
});

it("says whether the newest stream frame was cut, ignoring late frames and loads", () => {
    const store = useReplayStore.getState();
    store.enter("2026-01-01T00:30:00Z");
    expect(useReplayStore.getState().sampled).toBe(false);
    store.applyFrame([observationFixture(2, "2026-01-01T01:29:00Z")], "2026-01-01T01:30:00Z", 3600, true);
    expect(useReplayStore.getState().sampled).toBe(true);
    // The trailing-window load doesn't say, and a late frame is out of date.
    store.applyFrame([observationFixture(1, "2026-01-01T00:29:00Z")], "2026-01-01T00:30:00Z", 3600);
    store.applyFrame([], "2026-01-01T00:45:00Z", 3600, false);
    expect(useReplayStore.getState().sampled).toBe(true);
    store.exitToLive();
    expect(useReplayStore.getState().sampled).toBe(false);
});
