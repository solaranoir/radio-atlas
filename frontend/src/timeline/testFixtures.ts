import type { RadioObservation } from "../api/observations";
import type { ReplaySession } from "../api/replay";
import type { TimelineResponse } from "../api/timeline";
export class ReplaySocketFixture {
    static instances: ReplaySocketFixture[] = [];
    /** Set false to simulate a server that refuses connections. */
    static autoOpen = true;
    onopen: (() => void) | null = null;
    onmessage: ((event: {
        data: string;
    }) => void) | null = null;
    onclose: ((event?: {
        code: number;
    }) => void) | null = null;
    onerror: (() => void) | null = null;
    constructor() {
        ReplaySocketFixture.instances.push(this);
        queueMicrotask(() => { if (ReplaySocketFixture.autoOpen) this.onopen?.(); });
    }
    /** ``code`` simulates a server close, such as 1008 for an expired session. */
    close(code?: number) { this.onclose?.(code === undefined ? undefined : { code }); }
}
export const timelineFixture: TimelineResponse = {
    schema_version: 1, generated_at: "2026-01-02T00:00:00Z",
    history: { start_time: "2026-01-01T00:00:00Z", end_time: "2026-01-01T02:00:00.000001Z" },
    start_time: "2026-01-01T00:00:00Z", end_time: "2026-01-01T02:00:00.000001Z",
    source_resolution: "hour", bucket_seconds: 3600, density_coverage: "band_resolved_observations",
    aggregation_status: "unknown", next_event_cursor: null,
    buckets: [{ start_time: "2026-01-01T00:00:00Z", end_time: "2026-01-01T01:00:00Z", observation_count: 4, normalized_density: 1 }],
    events: [{ id: "peak", source: "timeline_activity", event_type: "activity_peak", label: "Activity peak", severity: "info", start_time: "2026-01-01T00:00:00Z", end_time: "2026-01-01T01:00:00Z", observation_count: 4, metadata: {} }],
};
export const replayFixture: ReplaySession = {
    session_id: "session", start_time: "2026-01-01T00:00:00Z", end_time: "2026-01-01T02:00:00.000001Z",
    position: "2026-01-01T00:00:00Z", state: "paused", speed: 1,
    created_at: "2026-01-02T00:00:00Z", updated_at: "2026-01-02T00:00:00Z",
};
export function observationFixture(id: number, observedAt: string): RadioObservation {
    return {
        id, provider_id: 1, sequence_number: id, sender_callsign: "K1ABC", receiver_callsign: "G4XYZ",
        sender_grid: "FN42", receiver_grid: "IO91", frequency_hz: 14074000, band: "20m", mode: "FT8",
        snr_db: -12, observed_at: observedAt, transmitted_at: null,
    };
}
