import { useEffect, useState } from "react";
import { ANOMALY_PAGE_LIMIT, fetchAnomalies, type AnomalyRange, type DetectedAnomaly } from "../api/anomalies";

export interface AnomalyEvents {
    anomalies: DetectedAnomaly[];
    loading: boolean;
    error: string | null;
    /** A full page came back, so some events in the range are not shown. */
    truncated: boolean;
}

const EMPTY: AnomalyEvents = { anomalies: [], loading: false, error: null, truncated: false };

/** Detector events overlapping the range. Obsolete responses are aborted and ignored. */
export function useAnomalyEvents(range: AnomalyRange | null): AnomalyEvents {
    const start = range?.start_time ?? null;
    const end = range?.end_time ?? null;
    const [state, setState] = useState<AnomalyEvents & { key: string | null }>({ ...EMPTY, key: null });
    const key = start && end ? `${start}/${end}` : null;

    useEffect(() => {
        if (!start || !end)
            return;
        const controller = new AbortController();
        const requested = `${start}/${end}`;
        void fetchAnomalies({ start_time: start, end_time: end }, controller.signal).then((anomalies) => {
            if (!controller.signal.aborted)
                setState({ anomalies, loading: false, error: null, truncated: anomalies.length >= ANOMALY_PAGE_LIMIT, key: requested });
        }).catch((error: unknown) => {
            if (!controller.signal.aborted)
                setState({ ...EMPTY, error: error instanceof Error ? error.message : "Anomalies could not load.", key: requested });
        });
        return () => controller.abort();
    }, [start, end]);

    if (!key)
        return EMPTY;
    // Until the current range answers, report loading rather than another range's events.
    if (state.key !== key)
        return { ...EMPTY, loading: true };
    return { anomalies: state.anomalies, loading: state.loading, error: state.error, truncated: state.truncated };
}
