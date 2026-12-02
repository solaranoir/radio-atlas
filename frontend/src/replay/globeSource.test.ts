import { expect, it } from "vitest";
import { observationFixture } from "../timeline/testFixtures";
import { globeSource } from "./globeSource";

const live = [observationFixture(1, "2026-12-01T00:00:00Z")];
const replayed = [observationFixture(2, "2026-01-01T00:29:00Z")];

it("uses live reports and the wall clock outside replay", () => {
    expect(globeSource(live, { mode: "live", position: null, observations: [] })).toEqual({ observations: live, now: undefined });
});

it("uses the replay buffer and measures age from the replay time", () => {
    const source = globeSource(live, { mode: "replay", position: "2026-01-01T00:30:00Z", observations: replayed });

    expect(source.observations).toBe(replayed);
    expect(source.now?.toISOString()).toBe("2026-01-01T00:30:00.000Z");
});
