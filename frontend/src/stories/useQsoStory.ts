import { useCallback, useEffect, useRef, useState } from "react";
import { requestStory, type StoryRequest, type StoryResult } from "../api/qsoStories";

export interface StoryState {
    result: StoryResult | null;
    loading: boolean;
    error: string | null;
    /** Ask for a new story (counts against the visitor's and event's limits). */
    regenerate: () => void;
    retry: () => void;
}

/** Load the story for one event; ``key`` names the event. */
export function useQsoStory(key: string, request: StoryRequest): StoryState {
    const [state, setState] = useState<{ key: string; attempt: number; result: StoryResult | null; error: string | null }>({ key: "", attempt: -1, result: null, error: null });
    const [attempt, setAttempt] = useState({ n: 0, regenerate: false });
    const latest = useRef(request);
    useEffect(() => {
        latest.current = request;
    });

    useEffect(() => {
        const controller = new AbortController();
        requestStory(latest.current, attempt.regenerate, controller.signal).then(
            (result) => {
                if (!controller.signal.aborted)
                    setState({ key, attempt: attempt.n, result, error: null });
            },
            (error: unknown) => {
                if (!controller.signal.aborted)
                    setState((previous) => ({ key, attempt: attempt.n, result: previous.key === key ? previous.result : null, error: error instanceof Error ? error.message : "The story couldn't be loaded." }));
            },
        );
        return () => controller.abort();
    }, [key, attempt]);

    const regenerate = useCallback(() => setAttempt((value) => ({ n: value.n + 1, regenerate: true })), []);
    const retry = useCallback(() => setAttempt((value) => ({ n: value.n + 1, regenerate: false })), []);
    const current = state.key === key;
    return {
        result: current ? state.result : null,
        loading: !current || state.attempt !== attempt.n,
        error: current && state.attempt === attempt.n ? state.error : null,
        regenerate,
        retry,
    };
}
