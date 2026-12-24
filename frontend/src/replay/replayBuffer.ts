import type { RadioObservation } from "../api/observations";
import { formatMicroseconds, timestampMicroseconds } from "../timeline/time";

/** Most observations the globe draws during replay, matching the live view's scale. */
export const REPLAY_BUFFER_LIMIT = 500;

const MINIMUM_WINDOW = 15n * 60n * 1_000_000n;

/** Cache parsed microsecond timestamps per observation object to avoid re-parsing on every frame. */
const parsedTimestampCache = new WeakMap<RadioObservation, bigint | null>();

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
    const cached = parsedTimestampCache.get(observation);
    if (cached !== undefined)
        return cached;
    let parsed: bigint | null;
    try {
        parsed = timestampMicroseconds(observation.observed_at);
    }
    catch {
        parsed = null;
    }
    parsedTimestampCache.set(observation, parsed);
    return parsed;
}

/**
 * Merge a stream frame into the buffer: dedupe by id, keep observations inside
 * the trailing window ending at ``position``, oldest first, newest ``limit`` only.
 *
 * Preserves ``current`` array identity when ``incoming`` is empty and all
 * existing entries remain inside the active window within ``limit``, avoiding
 * downstream React/Three.js updates on no-op replay ticks.
 */
export function mergeReplayObservations(current: readonly RadioObservation[], incoming: readonly RadioObservation[], position: string, speed: number, limit = REPLAY_BUFFER_LIMIT): RadioObservation[] {
    const end = timestampMicroseconds(position);
    const start = end - trailingWindowMicroseconds(speed);

    if (incoming.length === 0 && current.length <= limit) {
        let allValid = true;
        for (let index = 0; index < current.length; index += 1) {
            const time = observedAt(current[index]);
            if (time === null || time < start || time > end) {
                allValid = false;
                break;
            }
        }
        if (allValid)
            return current as RadioObservation[];
    }

    const byId = new Map<number, { time: bigint; observation: RadioObservation }>();
    for (let index = 0; index < current.length; index += 1) {
        const observation = current[index];
        const time = observedAt(observation);
        if (time !== null && time >= start && time <= end)
            byId.set(observation.id, { time, observation });
    }
    for (let index = 0; index < incoming.length; index += 1) {
        const observation = incoming[index];
        const time = observedAt(observation);
        if (time !== null && time >= start && time <= end)
            byId.set(observation.id, { time, observation });
    }
    const kept = [...byId.values()].sort((a, b) => a.time < b.time ? -1 : a.time > b.time ? 1 : a.observation.id - b.observation.id);
    const startIndex = Math.max(0, kept.length - limit);
    const result: RadioObservation[] = new Array(kept.length - startIndex);
    for (let index = startIndex; index < kept.length; index += 1) {
        result[index - startIndex] = kept[index].observation;
    }
    return result;
}
