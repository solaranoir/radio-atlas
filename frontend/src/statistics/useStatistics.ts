import { useEffect, useRef, useState } from "react";
import {
    fetchBandStatistics,
    fetchSolarCorrelation,
    fetchStationStatistics,
    type BandStatistics,
    type SolarCorrelation,
    type StationStatistics,
    type StatisticsQuery,
} from "../api/statistics";

export interface Resource<T> {
    data: T | null;
    /** True while a request for the current filters is in flight. */
    loading: boolean;
    error: string | null;
}

interface Loaded<T> {
    key: string;
    data: T | null;
    error: string | null;
}

/**
 * Load ``key``'s data, aborting obsolete requests. The previous data stays
 * until the new response lands, so charts keep their frame while reloading.
 */
function useResource<T>(key: string, load: (signal: AbortSignal) => Promise<T>): Resource<T> {
    const [loaded, setLoaded] = useState<Loaded<T>>({ key: "", data: null, error: null });
    // `load` is rebuilt every render; `key` names everything it depends on.
    const loader = useRef(load);
    useEffect(() => {
        loader.current = load;
    });

    useEffect(() => {
        const controller = new AbortController();
        loader.current(controller.signal).then(
            (data) => {
                if (!controller.signal.aborted)
                    setLoaded({ key, data, error: null });
            },
            (error: unknown) => {
                if (controller.signal.aborted)
                    return;
                setLoaded((previous) => ({
                    key,
                    data: previous.data,
                    error: error instanceof Error ? error.message : "Statistics could not load.",
                }));
            },
        );
        return () => controller.abort();
    }, [key]);

    return { data: loaded.data, loading: loaded.key !== key, error: loaded.key === key ? loaded.error : null };
}

export interface DashboardData {
    bands: Resource<BandStatistics[]>;
    stations: Resource<StationStatistics[]>;
    solar: Resource<SolarCorrelation>;
}

export function useStatistics(query: StatisticsQuery, callsign: string | null, solarMeasure: string): DashboardData {
    const base = JSON.stringify(query);
    const bands = useResource(`bands:${base}`, (signal) => fetchBandStatistics(query, signal));
    // Station rollups have no band or mode: only the time range applies.
    const stations = useResource(
        `stations:${query.start_time}:${query.end_time}:${query.resolution}:${callsign ?? ""}`,
        (signal) => fetchStationStatistics(query, callsign, signal),
    );
    const solar = useResource(`solar:${base}:${solarMeasure}`, (signal) => fetchSolarCorrelation(query, solarMeasure, signal));
    return { bands, stations, solar };
}
