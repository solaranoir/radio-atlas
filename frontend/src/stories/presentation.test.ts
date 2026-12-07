import { expect, it } from "vitest";
import { describeSource, formatMetric, formatUtc } from "./presentation";

it("writes metrics with units and the typical value", () => {
    expect(formatMetric({ name: "observation_count", value: 41230, unit: "reports", expected: 20000 })).toBe("observation count: 41,230 reports (typical 20,000 reports)");
    expect(formatMetric({ name: "kp", value: 7 })).toBe("kp: 7");
    expect(formatMetric({ name: "flag", value: null })).toBe("flag: —");
});

it("names each kind of source", () => {
    expect(describeSource({ type: "rollup", table: "analytics_band_hourly" })).toBe("Hourly totals (analytics_band_hourly)");
    expect(describeSource({ type: "statistic", statistic: "bands" })).toBe("Statistics (bands)");
    expect(describeSource({ type: "anomaly", detector_version: "v2" })).toBe("Anomaly detector v2");
    expect(describeSource({ type: "observations" })).toBe("Raw reports");
    expect(formatUtc("2026-11-20T14:00:00Z")).toBe("2026-11-20 14:00 UTC");
});
