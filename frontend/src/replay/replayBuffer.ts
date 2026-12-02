import type { RadioObservation } from "../api/observations";
import { formatMicroseconds, timestampMicroseconds } from "../timeline/time";

/** Most observations the globe draws during replay, matching the live view's scale. */
export const REPLAY_BUFFER_LIMIT = 500;

const MINIMUM_WINDOW = 15n * 60n * 1_000_000n;

/**
 * Historical time the globe shows behind the replay position.
 *
 * At least 15 minutes, and at least two stream frames (one second each) so fast
 * playback keeps the previous frame visible while the next arrives.
 */
export function trailingWindowMicroseconds(speed: number): bigint {
    const frames = BigInt(Math.ceil(Math.max(speed, 0) * 2_000_000));
    return frames > MINIMUM_WINDOW ? frames : MINIMUM_WINDOW;
}

export function trailingWindow(position: string, speed: number): { start_time: string; end_time: string } {
    const end = timestampMicroseconds(position);
    return { start_time: formatMicroseconds(end - trailingWindowMicroseconds(speed)), end_time: position };
}

function observedAt(observation: RadioObservation): bigint | null {
    try {
        return timestampMicroseconds(observation.observed_at);
    }
    catch {
        return null;
    }
}

/**
 * Merge a stream frame into the buffer: dedupe by id, keep observations inside
 * the trailing window ending at ``position``, oldest first, newest ``limit`` only.
 */
export function mergeReplayObservations(current: readonly RadioObservation[], incoming: readonly RadioObservation[], position: string, speed: number, limit = REPLAY_BUFFER_LIMIT): RadioObservation[] {
    const end = timestampMicroseconds(position);
    const start = end - trailingWindowMicroseconds(speed);
    const byId = new Map<number, { time: bigint; observation: RadioObservation }>();
    for (const observation of [...current, ...incoming]) {
        const time = observedAt(observation);
        if (time !== null && time >= start && time <= end)
            byId.set(observation.id, { time, observation });
    }
    const kept = [...byId.values()].sort((a, b) => a.time < b.time ? -1 : a.time > b.time ? 1 : a.observation.id - b.observation.id);
    return kept.slice(Math.max(0, kept.length - limit)).map((entry) => entry.observation);
}
