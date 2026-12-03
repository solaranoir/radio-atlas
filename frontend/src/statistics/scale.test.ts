import { expect, it } from "vitest";
import { formatAxisNumber, formatBucket, formatCount, formatSnr, formatTimeTick, linearScale, niceTicks, timeTicks } from "./scale";

it("maps a domain onto a range, centering a flat domain", () => {
    expect(linearScale(0, 10, 100, 200)(5)).toBe(150);
    expect(linearScale(3, 3, 0, 10)(3)).toBe(5);
});

it("chooses round ticks that bound the data", () => {
    expect(niceTicks(0, 87)).toEqual([0, 20, 40, 60, 80, 100]);
    expect(niceTicks(0, 1234)).toEqual([0, 200, 400, 600, 800, 1000, 1200, 1400]);
    expect(niceTicks(0, 4)).toEqual([0, 1, 2, 3, 4]);
    expect(niceTicks(-23.5, -4.2)).toEqual([-25, -20, -15, -10, -5, 0]);
    expect(niceTicks(0, 0)).toEqual([0, 1]);
    expect(niceTicks(5, 5)).toEqual([2, 3, 4, 5, 6, 7, 8]);
    expect(niceTicks(Number.NaN, 1)).toEqual([0, 1]);
});

it("places UTC-aligned time ticks at a readable step", () => {
    const start = Date.parse("2026-12-01T00:00:00Z");
    const day = timeTicks(start, start + 23 * 3_600_000, 6);
    expect(day.map((tick) => new Date(tick).getUTCHours())).toEqual([0, 6, 12, 18]);
    const month = timeTicks(start, start + 29 * 86_400_000, 6);
    expect(month.length).toBeLessThanOrEqual(6);
});

it("formats axis numbers in one style per axis", () => {
    expect(formatAxisNumber(2000, 8000)).toBe("2,000");
    expect(formatAxisNumber(20000, 40000)).toBe("20K");
    expect(formatCount(1234)).toBe("1,234");
    expect(formatCount(1_250_000)).toBe("1.3M");
    expect(formatSnr(-7.25)).toBe("-7.3 dB");
    expect(formatSnr(null)).toBe("No SNR");
});

it("labels ticks and buckets in UTC", () => {
    const time = Date.parse("2026-12-01T06:00:00Z");
    expect(formatTimeTick(time, 86_400_000)).toBe("06:00");
    expect(formatTimeTick(Date.parse("2026-12-01T00:00:00Z"), 86_400_000)).toBe("Dec 1");
    expect(formatTimeTick(time, 7 * 86_400_000)).toBe("Dec 1");
    expect(formatBucket(time, "hour")).toBe("Dec 1, 06:00 UTC");
    expect(formatBucket(time, "day")).toBe("Dec 1");
});
