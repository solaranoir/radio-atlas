import type { DetectedAnomaly } from "../api/anomalies";

export function anomalyFixture(overrides: Partial<DetectedAnomaly> = {}): DetectedAnomaly {
    const bucketStart = overrides.bucket_start ?? "2026-01-01T00:00:00Z";
    const bucketEnd = overrides.bucket_end ?? "2026-01-01T01:00:00Z";
    return {
        id: "a1", anomaly_type: "propagation", subtype: null, severity: "major", score: 0.71, resolution: "hour",
        bucket_start: bucketStart, bucket_end: bucketEnd, dimension_type: "band", dimension_key: "band=10m|mode=FT8",
        primary_metric: "observation_count", direction: "high", robust_z: 5.8,
        detector_version: "composite-v1.test", baseline_version: "seasonal-mad-v1.test",
        evidence: { explanation: "observation_count is 2,410 against an expected 380." },
        source_observations: { kind: "spots", href: "/api/v1/anomalies/a1/observations", start_time: bucketStart, end_time: bucketEnd, filters: { band: "10m", mode: "FT8" }, retained: true },
        ...overrides,
    };
}

export function stationAnomaly(id: string, callsign: string, severity: DetectedAnomaly["severity"] = "minor", direction = "receiver"): DetectedAnomaly {
    return anomalyFixture({ id, severity, anomaly_type: "station", dimension_type: "station", dimension_key: `callsign=${callsign}|direction=${direction}`, score: 0.55 });
}
