import { useCallback, useEffect, useState } from "react";
import {
    fetchBandForecasts,
    fetchStationForecasts,
    ForecastRequestError,
    type Forecasts,
} from "../api/forecasts";

export interface ForecastResource {
    data: Forecasts | null;
    /** True while a request for the current query is in flight. */
    loading: boolean;
    error: string | null;
    /** The API's error code, when it gave one. */
    errorCode: string | null;
    retry: () => void;
}

interface Loaded {
    key: string;
    data: Forecasts | null;
    error: string | null;
    errorCode: string | null;
}

/**
 * Load forecasts for ``key``, aborting obsolete requests. The previous data
 * stays until the new response lands, so the grid keeps its frame.
 */
function useForecastResource(key: string | null, load: (signal: AbortSignal) => Promise<Forecasts>): ForecastResource {
    const [loaded, setLoaded] = useState<Loaded>({ key: "", data: null, error: null, errorCode: null });
    const [attempt, setAttempt] = useState(0);
    const retry = useCallback(() => setAttempt((value) => value + 1), []);
    const requestKey = key === null ? null : `${key}#${attempt}`;

    useEffect(() => {
        if (requestKey === null)
            return;
        const controller = new AbortController();
        load(controller.signal).then(
            (data) => {
                if (!controller.signal.aborted)
                    setLoaded({ key: requestKey, data, error: null, errorCode: null });
            },
            (error: unknown) => {
                if (controller.signal.aborted)
                    return;
                setLoaded((previous) => ({
                    key: requestKey,
                    data: previous.data,
                    error: error instanceof Error ? error.message : "Forecasts couldn't be loaded.",
                    errorCode: error instanceof ForecastRequestError ? error.code : null,
                }));
            },
        );
        return () => controller.abort();
        // `load` is rebuilt every render; `requestKey` names everything it depends on.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [requestKey]);

    if (requestKey === null)
        return { data: null, loading: false, error: null, errorCode: null, retry };
    const current = loaded.key === requestKey;
    return {
        data: loaded.data,
        loading: !current,
        error: current ? loaded.error : null,
        errorCode: current ? loaded.errorCode : null,
        retry,
    };
}

/** Every band heard recently, for one mode (or all), over ``horizon`` hours. */
export function useBandForecasts(horizon: number, mode: string | null): ForecastResource {
    return useForecastResource(
        `bands|${horizon}|${mode ?? ""}`,
        (signal) => fetchBandForecasts({ horizon, bands: [], mode }, signal),
    );
}

/** One station's forecast, or nothing when no callsign is set. */
export function useStationForecast(horizon: number, callsign: string | null, direction: "sender" | "receiver"): ForecastResource {
    return useForecastResource(
        callsign ? `station|${horizon}|${callsign}|${direction}` : null,
        (signal) => fetchStationForecasts({ horizon, callsign: callsign!, direction }, signal),
    );
}
