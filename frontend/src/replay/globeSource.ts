import type { RadioObservation } from "../api/observations";
import type { ReplayViewState } from "./replayStore";

export interface GlobeSource {
    observations: RadioObservation[];
    /** Reference time for the globe's time-range filter; undefined means the wall clock. */
    now: Date | undefined;
}

/** Live reports, or the replay buffer measured from the replay time. */
export function globeSource(live: RadioObservation[], view: Pick<ReplayViewState, "mode" | "position" | "observations">): GlobeSource {
    if (view.mode !== "replay")
        return { observations: live, now: undefined };
    return { observations: view.observations, now: view.position ? new Date(view.position) : undefined };
}
