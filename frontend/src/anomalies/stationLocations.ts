import { useEffect, useMemo, useState } from "react";
import { fetchStation } from "../api/anomalies";
import type { RadioObservation } from "../api/observations";
import type { GeographicCoordinates } from "../globe/utilities/geographicCoordinates";
import { maidenheadToCoordinates } from "../globe/utilities/maidenhead";

/** Grid squares seen on the globe's current reports, by callsign. */
export function gridsFromObservations(observations: readonly RadioObservation[]): Map<string, string> {
    const grids = new Map<string, string>();
    for (const observation of observations) {
        if (observation.sender_grid)
            grids.set(observation.sender_callsign.toUpperCase(), observation.sender_grid);
        if (observation.receiver_grid)
            grids.set(observation.receiver_callsign.toUpperCase(), observation.receiver_grid);
    }
    return grids;
}

/**
 * Locations for station anomalies: from the reports already on the globe,
 * otherwise from `/api/v1/stations`. Lookups are cached for the session;
 * a station with no known location stays unplaced (it is still listed).
 */
export function useStationLocations(callsigns: readonly string[], observations: readonly RadioObservation[]): Map<string, GeographicCoordinates> {
    const local = useMemo(() => gridsFromObservations(observations), [observations]);
    const [fetched, setFetched] = useState<Map<string, GeographicCoordinates | null>>(() => new Map());
    const wanted = callsigns.map((callsign) => callsign.toUpperCase());
    const missing = [...new Set(wanted)].filter((callsign) => !local.has(callsign) && !fetched.has(callsign)).sort();
    const missingKey = missing.join(",");

    useEffect(() => {
        if (!missingKey)
            return;
        const controller = new AbortController();
        void Promise.all(missingKey.split(",").map(async (callsign) => {
            try {
                const station = await fetchStation(callsign, controller.signal);
                if (station?.latitude != null && station.longitude != null)
                    return [callsign, { latitude: station.latitude, longitude: station.longitude }] as const;
                return [callsign, station?.grid_square ? maidenheadToCoordinates(station.grid_square) : null] as const;
            }
            catch {
                return [callsign, null] as const;
            }
        })).then((entries) => {
            if (!controller.signal.aborted)
                setFetched((current) => new Map([...current, ...entries]));
        });
        return () => controller.abort();
    }, [missingKey]);

    const wantedKey = wanted.join(",");
    return useMemo(() => {
        const locations = new Map<string, GeographicCoordinates>();
        for (const callsign of wantedKey ? wantedKey.split(",") : []) {
            const grid = local.get(callsign);
            const location = grid ? maidenheadToCoordinates(grid) : fetched.get(callsign);
            if (location)
                locations.set(callsign, location);
        }
        return locations;
    }, [wantedKey, local, fetched]);
}
