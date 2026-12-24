import { expect, it } from "vitest";
import { observationFixture } from "../timeline/testFixtures";
import { mergeReplayObservations, trailingWindow, trailingWindowMicroseconds } from "./replayBuffer";

const MINUTE = 60_000_000n;

it("keeps at least 15 minutes and at least two frames of history", () => {
    expect(trailingWindowMicroseconds(1)).toBe(15n * MINUTE);
    expect(trailingWindowMicroseconds(60)).toBe(15n * MINUTE);
    expect(trailingWindowMicroseconds(3600)).toBe(120n * MINUTE);
    expect(trailingWindow("2026-01-01T02:00:00Z", 3600)).toEqual({ start_time: "2026-01-01T00:00:00.000000Z", end_time: "2026-01-01T02:00:00Z" });
});

it("dedupes, orders oldest first and keeps only the trailing window", () => {
    const merged = mergeReplayObservations(
        [observationFixture(1, "2026-01-01T00:40:00Z"), observationFixture(2, "2026-01-01T00:55:00Z")],
        [observationFixture(4, "2026-01-01T00:50:00Z"), observationFixture(2, "2026-01-01T00:55:00Z"), observationFixture(3, "2026-01-01T00:50:00Z"), observationFixture(5, "2026-01-01T01:00:01Z")],
        "2026-01-01T01:00:00Z", 1,
    );

    // 00:40 is older than 15 minutes; 01:00:01 is after the replay position.
    expect(merged.map((o) => o.id)).toEqual([3, 4, 2]);
});

it("keeps the newest observations when over the limit and skips bad timestamps", () => {
    const rows = [0, 1, 2, 3].map((minute) => observationFixture(minute, `2026-01-01T00:5${minute}:00Z`));
    const merged = mergeReplayObservations([], [...rows, observationFixture(9, "not a time")], "2026-01-01T01:00:00Z", 1, 2);

    expect(merged.map((o) => o.id)).toEqual([2, 3]);
});

it("preserves array identity on empty frames when no buffered observations expire", () => {
    const current = [
        observationFixture(1, "2026-01-01T00:50:00Z"),
        observationFixture(2, "2026-01-01T00:55:00Z"),
    ];

    const unchanged = mergeReplayObservations(current, [], "2026-01-01T01:00:00Z", 1);
    expect(unchanged).toBe(current);

    const expired = mergeReplayObservations(current, [], "2026-01-01T01:06:00Z", 1);
    expect(expired).not.toBe(current);
    expect(expired.map((o) => o.id)).toEqual([2]);
});
