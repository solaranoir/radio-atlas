import type { BandStatistics, SolarCorrelation, StationStatistics } from "../api/statistics";

export function bandRow(bucket: string, band: string, count: number, overrides: { mode?: string; snr?: number | null; samples?: number } = {}): BandStatistics {
    const snr = overrides.snr === undefined ? -10 : overrides.snr;
    const samples = overrides.samples ?? (snr === null ? 0 : count);
    return {
        bucket_start: bucket,
        bucket_end: bucket,
        resolution: "hour",
        band,
        mode: overrides.mode ?? "FT8",
        activity: { observation_count: count, active_station_count: 1, baseline_observation_count: null, opening_strength: null },
        signal_quality: { snr_sample_count: samples, snr_coverage: null, average_snr_db: snr, minimum_snr_db: null, maximum_snr_db: null },
    };
}

export function stationRow(callsign: string, sent: number, received: number): StationStatistics {
    return {
        callsign,
        activity: { sender_activity: sent, receiver_activity: received, total_station_activity: sent + received },
        signal_quality: { snr_sample_count: 0, snr_coverage: null, average_snr_db: null, minimum_snr_db: null, maximum_snr_db: null },
    };
}

export function solarFixture(points: SolarCorrelation["points"] = [], correlation: number | null = null): SolarCorrelation {
    return {
        observation_type: "kp_index",
        activity: { correlation, sample_count: points.length },
        signal_quality: { correlation: null, sample_count: 0 },
        points,
    };
}
