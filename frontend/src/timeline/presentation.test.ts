import { describe, expect, it } from "vitest";
import { formatTimelineTime, formatWindowDuration, replayAnnouncement } from "./presentation";
it("uses readable dates and UTC independently of the user's timezone", () => {
    expect(formatTimelineTime("2026-10-09T14:30:00Z")).toContain("Oct 9, 2026");
    expect(formatTimelineTime("2026-10-09T16:30:00+02:00")).toContain("14:30:00");
    expect(formatTimelineTime("2026-10-09T14:30:00Z", true)).toContain("14:30");
    expect(formatTimelineTime("2026-10-09T14:30:00Z", true)).not.toContain("2026");
});
it("describes the visible duration in sensible human units", () => {
    const start_time = "2026-10-09T00:00:00Z";
    expect(formatWindowDuration({ start_time, end_time: "2026-10-09T00:00:00.000001Z" })).toBe("Less than a second");
    expect(formatWindowDuration({ start_time, end_time: "2026-10-09T00:00:01Z" })).toBe("1 second");
    expect(formatWindowDuration({ start_time, end_time: "2026-10-09T00:30:00Z" })).toBe("30 minutes");
    expect(formatWindowDuration({ start_time, end_time: "2026-10-09T02:00:00Z" })).toBe("2 hours");
    expect(formatWindowDuration({ start_time, end_time: "2026-10-11T00:00:00Z" })).toBe("2 days");
});

describe("replayAnnouncement", () => {
    const at = (state: string, speed = 60) => ({ state, position: "2026-01-01T00:30:00Z", speed });

    it("names state changes, never each new position", () => {
        expect(replayAnnouncement(true, at("paused"))).toBe("Moving the replay time…");
        expect(replayAnnouncement(false, null)).toBe("");
        expect(replayAnnouncement(false, at("paused"))).toMatch(/^Ready to play from .* UTC\.$/);
        expect(replayAnnouncement(false, at("completed"))).toBe("Replay reached the end of history.");
        expect(replayAnnouncement(false, at("playing", 1))).toBe("Playing at real time.");
        expect(replayAnnouncement(false, at("playing", 3600))).toBe("Playing at 1 hour per second.");
        expect(replayAnnouncement(false, at("playing", 10))).toBe("Playing at 10 times speed.");
        // While playing, a new position doesn't change what's announced.
        expect(replayAnnouncement(false, { ...at("playing"), position: "2026-01-01T01:00:00Z" })).toBe(replayAnnouncement(false, at("playing")));
    });
});
