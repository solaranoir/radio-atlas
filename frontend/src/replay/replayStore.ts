import { create } from "zustand";
import type { RadioObservation } from "../api/observations";
import { timestampMicroseconds } from "../timeline/time";
import { mergeReplayObservations } from "./replayBuffer";

/**
 * What the globe draws: live observations, or the replay buffer.
 *
 * The timeline owns the replay session and writes here; the globe only reads.
 */
export interface ReplayViewState {
    mode: "live" | "replay";
    position: string | null;
    observations: RadioObservation[];
    /** Loading observations from before the replay position after a seek. */
    loading: boolean;
    /**
     * The newest stream frame held more reports than the server sends (it
     * sends the newest 500 of each frame's window, issue #106).
     */
    sampled: boolean;
    error: string | null;
    enter: (position: string) => void;
    applyFrame: (observations: readonly RadioObservation[], position: string, speed: number, truncated?: boolean) => void;
    finishLoading: (error?: string) => void;
    exitToLive: () => void;
}

const LIVE = { mode: "live" as const, position: null, observations: [], loading: false, sampled: false, error: null };

export const useReplayStore = create<ReplayViewState>((set) => ({
    ...LIVE,
    enter: (position) => set({ mode: "replay", position, observations: [], loading: true, sampled: false, error: null }),
    // Frames can land after a later one (the post-seek load races playback): never move back.
    applyFrame: (observations, position, speed, truncated) => set((state) => {
        if (state.mode !== "replay")
            return state;
        const stale = state.position !== null && timestampMicroseconds(state.position) > timestampMicroseconds(position);
        const latest = stale && state.position ? state.position : position;
        // Only stream frames say whether they were cut; a late frame doesn't change it.
        const sampled = truncated === undefined || stale ? state.sampled : truncated;
        return { position: latest, sampled, observations: mergeReplayObservations(state.observations, observations, latest, speed) };
    }),
    finishLoading: (error) => set({ loading: false, error: error ?? null }),
    exitToLive: () => set(LIVE),
}));
