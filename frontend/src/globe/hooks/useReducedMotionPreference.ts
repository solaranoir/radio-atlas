import {
  useEffect,
  useMemo,
  useState,
} from "react";

import {
  useGlobeStore,
} from "../state/globeStore";
import {
  resolveReducedMotion,
} from "../utilities/motionPreference";

const REDUCED_MOTION_QUERY =
  "(prefers-reduced-motion: reduce)";

export function useReducedMotionPreference(): boolean {
  const motionPreference =
    useGlobeStore(
      (state) =>
        state.motionPreference,
    );

  const [
    systemPrefersReducedMotion,
    setSystemPrefersReducedMotion,
  ] = useState(
    () =>
      window.matchMedia?.(
        REDUCED_MOTION_QUERY,
      ).matches ?? false,
  );

  useEffect(() => {
    // Not every environment has matchMedia (jsdom, for one): assume no preference.
    if (typeof window.matchMedia !== "function") {
      return;
    }

    const mediaQuery =
      window.matchMedia(
        REDUCED_MOTION_QUERY,
      );

    const handleChange = (
      event: MediaQueryListEvent,
    ): void => {
      setSystemPrefersReducedMotion(
        event.matches,
      );
    };

    mediaQuery.addEventListener(
      "change",
      handleChange,
    );

    return () => {
      mediaQuery.removeEventListener(
        "change",
        handleChange,
      );
    };
  }, []);

  return useMemo(
    () =>
      resolveReducedMotion(
        motionPreference,
        systemPrefersReducedMotion,
      ),
    [
      motionPreference,
      systemPrefersReducedMotion,
    ],
  );
}
