import { useEffect } from "react";
import { useReducedMotionPreference } from "./globe/hooks/useReducedMotionPreference";
import { loadMotionPreference } from "./globe/preferences/motionPreferences";
import { useGlobeStore } from "./globe/state/globeStore";

/**
 * Applies the Animation setting to every view (Phase 5 Story 1.4).
 *
 * Loads the saved setting at start-up, resolves "System" against the
 * reduced-motion media query, and sets <html data-motion>, which index.css
 * uses to stop transitions and animations app-wide. The globe reads the same
 * resolved value for its own animation.
 */
export function useAppMotion(): void {
    const setMotionPreference = useGlobeStore((state) => state.setMotionPreference);
    useEffect(() => { setMotionPreference(loadMotionPreference()); }, [setMotionPreference]);
    const reduced = useReducedMotionPreference();
    useEffect(() => {
        document.documentElement.dataset.motion = reduced ? "reduced" : "full";
    }, [reduced]);
}
