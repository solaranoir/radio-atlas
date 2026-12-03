import { expect, it } from "vitest";
import { bandActivitySeries, bandSummary, bandTotals, bucketTimes, compareBands } from "./aggregate";
import { bandRow } from "./testFixtures";

const h0 = "2026-12-01T00:00:00Z";
const h1 = "2026-12-01T01:00:00Z";
const h2 = "2026-12-01T02:00:00Z";
const times = bucketTimes(h0, "2026-12-01T03:00:00Z", 3_600_000);

it("lists bucket starts in the half-open range", () => {
    expect(times.map((time) => new Date(time).toISOString())).toEqual([
        "2026-12-01T00:00:00.000Z",
        "2026-12-01T01:00:00.000Z",
        "2026-12-01T02:00:00.000Z",
    ]);
});

it("sums modes per band, zero-fills quiet bands, and leaves outages as gaps", () => {
    const series = bandActivitySeries([
        bandRow(h0, "20m", 5),
        bandRow(h0, "20m", 3, { mode: "FT4" }),
        bandRow(h0, "10m", 2),
        bandRow(h2, "10m", 4),
        // h1 has no rows at all: an outage.
    ], times);

    expect(series.map((item) => item.key)).toEqual(["20m", "10m"]);
    expect(series[0].points.map((point) => point.value)).toEqual([8, null, 0]);
    expect(series[1].points.map((point) => point.value)).toEqual([2, null, 4]);
});

it("totals bands busiest first with SNR weighted by samples", () => {
    const totals = bandTotals([
        bandRow(h0, "20m", 30, { snr: -10, samples: 30 }),
        bandRow(h1, "20m", 10, { snr: -2, samples: 10 }),
        bandRow(h0, "15m", 10, { snr: null }),
    ]);

    expect(totals).toEqual([
        { band: "20m", observations: 40, averageSnrDb: -8, share: 0.8 },
        { band: "15m", observations: 10, averageSnrDb: null, share: 0.2 },
    ]);
});

it("summarizes the range", () => {
    expect(bandSummary([bandRow(h0, "17m", 6, { snr: -4 }), bandRow(h1, "12m", 2, { snr: -12 })])).toEqual({
        observations: 8,
        averageSnrDb: -6,
        busiestBand: "17m",
        buckets: 2,
    });
    expect(bandSummary([])).toEqual({ observations: 0, averageSnrDb: null, busiestBand: null, buckets: 0 });
});

it("orders bands long wavelength first, unknown bands last", () => {
    expect(["10m", "unknown", "20m", "15m", "aa"].sort(compareBands)).toEqual(["20m", "15m", "10m", "aa", "unknown"]);
});
