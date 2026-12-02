import { expect, it } from "vitest";
import { activeAt, bySeverity, clusterByPosition, countLabel, dimensionLabel, directionLabel, mostSevere, severityStyle, stationOf, typeLabel } from "./presentation";
import { anomalyFixture, stationAnomaly } from "./testFixtures";

it("labels each dimension type for people", () => {
    expect(dimensionLabel(anomalyFixture())).toBe("10m FT8");
    expect(dimensionLabel(stationAnomaly("s", "K1ABC"))).toBe("K1ABC (receiving)");
    expect(dimensionLabel(stationAnomaly("s", "K1ABC", "minor", "sender"))).toBe("K1ABC (transmitting)");
    expect(dimensionLabel({ dimension_type: "solar", dimension_key: "observation_type=kp_index" })).toBe("Kp index");
    expect(dimensionLabel({ dimension_type: "solar", dimension_key: "observation_type=xray_flux" })).toBe("xray_flux");
    expect(dimensionLabel({ dimension_type: "band", dimension_key: "garbled" })).toBe("garbled");
    expect(typeLabel("solar")).toBe("Space weather");
    expect(directionLabel("low")).toBe("Lower than expected");
    expect(countLabel(1)).toBe("1 anomaly");
    expect(countLabel(1200)).toBe("1,200 anomalies");
});

it("orders by severity then score and identifies stations", () => {
    const minor = stationAnomaly("m", "K1ABC");
    const weak = anomalyFixture({ id: "w", score: 0.6 });
    const strong = anomalyFixture({ id: "s", score: 0.9 });

    expect([minor, weak, strong].sort(bySeverity).map((a) => a.id)).toEqual(["s", "w", "m"]);
    expect(mostSevere([minor, weak])?.id).toBe("w");
    expect(stationOf(minor)).toEqual({ callsign: "K1ABC", direction: "receiver" });
    expect(stationOf(weak)).toBeNull();
    expect(severityStyle("critical").rank).toBe(3);
});

it("treats buckets as half-open when finding active events", () => {
    const anomaly = anomalyFixture();

    expect(activeAt([anomaly], "2026-01-01T00:00:00Z")).toHaveLength(1);
    expect(activeAt([anomaly], "2026-01-01T00:59:59.999999Z")).toHaveLength(1);
    expect(activeAt([anomaly], "2026-01-01T01:00:00Z")).toHaveLength(0);
});

it("clusters events into lane slots so markers never overlap", () => {
    const range = { start_time: "2026-01-01T00:00:00Z", end_time: "2026-01-01T10:00:00Z" };
    const first = anomalyFixture({ id: "first", severity: "minor" });
    const nextHour = anomalyFixture({ id: "next", bucket_start: "2026-01-01T01:00:00Z", bucket_end: "2026-01-01T02:00:00Z" });
    const daily = anomalyFixture({ id: "day", severity: "critical", resolution: "day", bucket_start: "2025-12-31T00:00:00Z", bucket_end: "2026-01-01T00:00:00Z" });
    const last = anomalyFixture({ id: "last", bucket_start: "2026-01-01T10:00:00Z", bucket_end: "2026-01-01T11:00:00Z" });

    const wide = clusterByPosition([nextHour, first, last], range, 10);
    expect(wide.map((c) => [c.key, c.fraction, c.anomalies.map((a) => a.id)])).toEqual([["0", 0.05, ["first"]], ["1", 0.15, ["next"]], ["9", 0.95, ["last"]]]);

    const [narrow] = clusterByPosition([first, nextHour, daily], range, 2);
    expect(narrow.anomalies.map((a) => a.id)).toEqual(["day", "next", "first"]);
    expect([narrow.start, narrow.end]).toEqual(["2025-12-31T00:00:00Z", "2026-01-01T02:00:00Z"]);
    expect(clusterByPosition([first], range, 0)).toHaveLength(1);
});
