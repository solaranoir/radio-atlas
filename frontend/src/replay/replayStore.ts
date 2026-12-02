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
    error: string | null;
    enter: (position: string) => void;
    applyFrame: (observations: readonly RadioObservation[], position: string, speed: number) => void;
    finishLoading: (error?: string) => void;
    exitToLive: () => void;
}

const LIVE = { mode: "live" as const, position: null, observations: [], loading: false, error: null };

export const useReplayStore = create<ReplayViewState>((set) => ({
    ...LIVE,
    enter: (position) => set({ mode: "replay", position, observations: [], loading: true, error: null }),
    // Frames can land after a later one (the post-seek load races playback): never move back.
    applyFrame: (observations, position, speed) => set((state) => {
        if (state.mode !== "replay")
            return state;
        const latest = state.position && timestampMicroseconds(state.position) > timestampMicroseconds(position) ? state.position : position;
        return { position: latest, observations: mergeReplayObservations(state.observations, observations, latest, speed) };
    }),
    finishLoading: (error) => set({ loading: false, error: error ?? null }),
    exitToLive: () => set(LIVE),
}));
