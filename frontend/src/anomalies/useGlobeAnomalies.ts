import { useEffect, useMemo, useState } from "react";
import type { AnomalyRange, DetectedAnomaly } from "../api/anomalies";
import type { RadioObservation } from "../api/observations";
import type { Anomaly } from "../globe/types/anomaly";
import { formatTimelineTime } from "../timeline/presentation";
import { activeAt, bySeverity, severityStyle, stationOf } from "./presentation";
import { useStationLocations } from "./stationLocations";
import { useAnomalyEvents } from "./useAnomalyEvents";

/** Live mode shows events from buckets that ended this recently (scoring lags the clock). */
export const LIVE_LOOKBACK_HOURS = 2;
const LIVE_REFRESH_MS = 60_000;

/**
 * The API query for the globe. Replay asks for events overlapping the start of
 * the replay hour, so the query only changes once an hour of playback; live
 * asks for the recent window, rounded to five minutes.
 */
export function globeAnomalyWindow(mode: "live" | "replay", position: string | null, now: Date): AnomalyRange {
    if (mode === "replay" && position) {
        const hour = new Date(position);
        hour.setUTCMinutes(0, 0, 0);
        return { start_time: hour.toISOString(), end_time: hour.toISOString() };
    }
    const end = new Date(Math.floor(now.getTime() / 300_000) * 300_000);
    const start = new Date(end.getTime() - LIVE_LOOKBACK_HOURS * 3_600_000);
    return { start_time: start.toISOString(), end_time: end.toISOString() };
}

export function stationMarkers(anomalies: readonly DetectedAnomaly[], locations: ReadonlyMap<string, Anomaly["location"]>): Anomaly[] {
    return anomalies.flatMap((anomaly) => {
        const station = stationOf(anomaly);
        const location = station && locations.get(station.callsign.toUpperCase());
        if (!location)
            return [];
        const style = severityStyle(anomaly.severity);
        return [{ id: anomaly.id, location, severity: style.intensity, color: style.hex }];
    });
}

export interface GlobeAnomalies {
    /** Events to list, most severe first. */
    active: DetectedAnomaly[];
    /** Station events placed on the globe. */
    markers: Anomaly[];
    heading: string;
    error: string | null;
    unplaced: number;
}

export function useGlobeAnomalies(mode: "live" | "replay", position: string | null, observations: readonly RadioObservation[]): GlobeAnomalies {
    const [now, setNow] = useState(() => new Date());
    useEffect(() => {
        if (mode !== "live")
            return;
        const timer = setInterval(() => setNow(new Date()), LIVE_REFRESH_MS);
        return () => clearInterval(timer);
    }, [mode]);

    const query = globeAnomalyWindow(mode, position, now);
    const events = useAnomalyEvents(query);
    const replaying = mode === "replay" && position !== null;
    const active = useMemo(
        () => [...(replaying ? activeAt(events.anomalies, position) : events.anomalies)].sort(bySeverity),
        [events.anomalies, replaying, position],
    );
    const callsigns = useMemo(() => active.flatMap((anomaly) => stationOf(anomaly)?.callsign ?? []), [active]);
    const locations = useStationLocations(callsigns, observations);
    const markers = useMemo(() => stationMarkers(active, locations), [active, locations]);

    return {
        active,
        markers,
        heading: replaying ? `Anomalies at ${formatTimelineTime(position, true)} UTC` : `Anomalies, last ${LIVE_LOOKBACK_HOURS} hours`,
        error: events.error,
        unplaced: callsigns.length - markers.length,
    };
}
