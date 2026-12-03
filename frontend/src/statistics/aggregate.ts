import type { BandStatistics } from "../api/statistics";

export interface SeriesPoint {
    time: number;
    /** Null where no band reported anything: likely an ingestion gap, not zero. */
    value: number | null;
}

export interface Series {
    key: string;
    label: string;
    points: SeriesPoint[];
}

export interface BandTotal {
    band: string;
    observations: number;
    /** Weighted by SNR sample count; null when no SNR was reported. */
    averageSnrDb: number | null;
    share: number;
}

export interface BandSummary {
    observations: number;
    averageSnrDb: number | null;
    busiestBand: string | null;
    buckets: number;
}

const BAND_ORDER = ["160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "2m"];

/** Long wavelength first, the way operators read a band list. */
export function compareBands(a: string, b: string): number {
    const rank = (band: string) => {
        const index = BAND_ORDER.indexOf(band);
        return index === -1 ? BAND_ORDER.length : index;
    };
    return rank(a) - rank(b) || a.localeCompare(b);
}

/**
 * Observations per band over time, summed across modes.
 *
 * Every bucket where any band has a rollup is a point on every line: a band
 * that is missing there had no observations (zero). Buckets with no rollups at
 * all are left null so an ingestion outage reads as a gap, not a dip to zero.
 */
export function bandActivitySeries(rows: readonly BandStatistics[], times: readonly number[]): Series[] {
    const byBand = new Map<string, Map<number, number>>();
    const active = new Set<number>();
    for (const row of rows) {
        const time = Date.parse(row.bucket_start);
        active.add(time);
        const counts = byBand.get(row.band) ?? new Map<number, number>();
        counts.set(time, (counts.get(time) ?? 0) + row.activity.observation_count);
        byBand.set(row.band, counts);
    }
    return [...byBand.keys()].sort(compareBands).map((band) => {
        const counts = byBand.get(band)!;
        return {
            key: band,
            label: band,
            points: times.map((time) => ({ time, value: active.has(time) ? counts.get(time) ?? 0 : null })),
        };
    });
}

/** Bucket start times covering [start, end) at the given step. */
export function bucketTimes(start: string, end: string, stepMs: number): number[] {
    const times: number[] = [];
    for (let time = Date.parse(start); time < Date.parse(end); time += stepMs)
        times.push(time);
    return times;
}

function weightedSnr(rows: readonly BandStatistics[]): number | null {
    let samples = 0;
    let sum = 0;
    for (const row of rows) {
        const { snr_sample_count: count, average_snr_db: average } = row.signal_quality;
        if (count > 0 && average !== null) {
            samples += count;
            sum += average * count;
        }
    }
    return samples ? sum / samples : null;
}

/** Totals per band, busiest first. */
export function bandTotals(rows: readonly BandStatistics[]): BandTotal[] {
    const byBand = new Map<string, BandStatistics[]>();
    for (const row of rows)
        byBand.set(row.band, [...(byBand.get(row.band) ?? []), row]);
    const total = rows.reduce((sum, row) => sum + row.activity.observation_count, 0);
    return [...byBand.entries()]
        .map(([band, bandRows]) => {
            const observations = bandRows.reduce((sum, row) => sum + row.activity.observation_count, 0);
            return { band, observations, averageSnrDb: weightedSnr(bandRows), share: total ? observations / total : 0 };
        })
        .sort((a, b) => b.observations - a.observations || compareBands(a.band, b.band));
}

export function bandSummary(rows: readonly BandStatistics[]): BandSummary {
    const totals = bandTotals(rows);
    return {
        observations: totals.reduce((sum, item) => sum + item.observations, 0),
        averageSnrDb: weightedSnr(rows),
        busiestBand: totals[0]?.band ?? null,
        buckets: new Set(rows.map((row) => row.bucket_start)).size,
    };
}
