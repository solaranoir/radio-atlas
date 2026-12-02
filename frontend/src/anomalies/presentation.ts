import type { AnomalySeverity, AnomalyType, DetectedAnomaly } from "../api/anomalies";
import { positionFraction, timestampMicroseconds } from "../timeline/time";

export interface SeverityStyle {
    label: string;
    rank: number;
    /** CSS color, readable on the dark panels. */
    color: string;
    /** Same color for three.js. */
    hex: number;
    /** Marker intensity for the globe's flare, 0–1. */
    intensity: number;
}

// Violet → orange → rose: distinct from the blue density bars and the
// yellow busy-period markers. Severity is also given as text and marker size,
// never by color alone.
export const SEVERITY_STYLES: Record<AnomalySeverity, SeverityStyle> = {
    info: { label: "Info", rank: 0, color: "#a5b4fc", hex: 0xa5b4fc, intensity: 0.3 },
    minor: { label: "Minor", rank: 1, color: "#c084fc", hex: 0xc084fc, intensity: 0.5 },
    major: { label: "Major", rank: 2, color: "#fb923c", hex: 0xfb923c, intensity: 0.75 },
    critical: { label: "Critical", rank: 3, color: "#fb7185", hex: 0xfb7185, intensity: 1 },
};

const TYPE_LABELS: Record<AnomalyType, string> = {
    propagation: "Band activity",
    station: "Station activity",
    solar: "Space weather",
};

const OBSERVATION_TYPES: Record<string, string> = { kp_index: "Kp index" };

export function severityStyle(severity: AnomalySeverity): SeverityStyle {
    return SEVERITY_STYLES[severity] ?? SEVERITY_STYLES.info;
}

export function typeLabel(type: AnomalyType): string {
    return TYPE_LABELS[type] ?? type;
}

function parts(key: string): Record<string, string> {
    return Object.fromEntries(key.split("|").map((part) => {
        const index = part.indexOf("=");
        return index < 0 ? [part, ""] : [part.slice(0, index), part.slice(index + 1)];
    }));
}

/** "10m FT8", "K1ABC (receiving)", "Kp index". */
export function dimensionLabel(anomaly: Pick<DetectedAnomaly, "dimension_type" | "dimension_key">): string {
    const fields = parts(anomaly.dimension_key);
    if (anomaly.dimension_type === "band")
        return [fields.band, fields.mode].filter(Boolean).join(" ") || anomaly.dimension_key;
    if (anomaly.dimension_type === "station")
        return fields.callsign ? `${fields.callsign} (${fields.direction === "sender" ? "transmitting" : "receiving"})` : anomaly.dimension_key;
    return OBSERVATION_TYPES[fields.observation_type] ?? fields.observation_type ?? anomaly.dimension_key;
}

export function stationOf(anomaly: DetectedAnomaly): { callsign: string; direction: "sender" | "receiver" } | null {
    if (anomaly.dimension_type !== "station")
        return null;
    const fields = parts(anomaly.dimension_key);
    if (!fields.callsign)
        return null;
    return { callsign: fields.callsign, direction: fields.direction === "sender" ? "sender" : "receiver" };
}

export function directionLabel(direction: string): string {
    return direction === "high" ? "Higher than expected" : direction === "low" ? "Lower than expected" : direction;
}

/** Most severe first, then highest score. */
export function bySeverity(a: DetectedAnomaly, b: DetectedAnomaly): number {
    return severityStyle(b.severity).rank - severityStyle(a.severity).rank || b.score - a.score;
}

export function mostSevere(anomalies: readonly DetectedAnomaly[]): DetectedAnomaly | undefined {
    return [...anomalies].sort(bySeverity)[0];
}

/** Events whose half-open bucket [start, end) contains the instant. */
export function activeAt(anomalies: readonly DetectedAnomaly[], instant: string): DetectedAnomaly[] {
    const time = timestampMicroseconds(instant);
    return anomalies.filter((anomaly) => timestampMicroseconds(anomaly.bucket_start) <= time && time < timestampMicroseconds(anomaly.bucket_end));
}

export interface AnomalyCluster {
    /** Stable key: the slot index. */
    key: string;
    /** Marker position, the slot's center, 0–1. */
    fraction: number;
    /** Earliest bucket start and latest bucket end in the cluster. */
    start: string;
    end: string;
    /** Most severe first. */
    anomalies: DetectedAnomaly[];
}

/** Narrowest slot, in pixels, so 24px marker buttons never overlap. */
export const MARKER_SLOT_PX = 28;

/**
 * One timeline marker per slot of the lane. Hours are often narrower than a
 * marker, so events whose bucket starts fall in the same slot share one.
 */
export function clusterByPosition(anomalies: readonly DetectedAnomaly[], range: { start_time: string; end_time: string }, slots: number): AnomalyCluster[] {
    const count = Math.max(1, Math.floor(slots));
    const clusters = new Map<number, AnomalyCluster>();
    for (const anomaly of anomalies) {
        const slot = Math.min(count - 1, Math.floor(positionFraction(range, anomaly.bucket_start) * count));
        const cluster = clusters.get(slot);
        if (!cluster) {
            clusters.set(slot, { key: String(slot), fraction: (slot + 0.5) / count, start: anomaly.bucket_start, end: anomaly.bucket_end, anomalies: [anomaly] });
            continue;
        }
        cluster.anomalies.push(anomaly);
        if (timestampMicroseconds(anomaly.bucket_start) < timestampMicroseconds(cluster.start))
            cluster.start = anomaly.bucket_start;
        if (timestampMicroseconds(anomaly.bucket_end) > timestampMicroseconds(cluster.end))
            cluster.end = anomaly.bucket_end;
    }
    return [...clusters.entries()].sort(([a], [b]) => a - b).map(([, cluster]) => ({ ...cluster, anomalies: cluster.anomalies.sort(bySeverity) }));
}

export function countLabel(count: number): string {
    return `${count.toLocaleString()} ${count === 1 ? "anomaly" : "anomalies"}`;
}
