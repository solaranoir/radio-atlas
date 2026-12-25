import { useSyncExternalStore } from "react";

export type AppView = "globe" | "statistics" | "forecasts";

export const VIEW_HASH: Record<AppView, string> = {
    globe: "#/",
    statistics: "#/statistics",
    forecasts: "#/forecasts",
};

export function viewForHash(hash: string): AppView {
    const view = hash.replace(/^#\/?/, "").split(/[/?]/)[0];
    return view === "statistics" || view === "forecasts" ? view : "globe";
}

function subscribe(onChange: () => void): () => void {
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
}

/** The view named by the URL hash, so views can be linked and use Back. */
export function useAppView(): AppView {
    return useSyncExternalStore(subscribe, () => viewForHash(window.location.hash), () => "globe");
}

const preloaded = new Set<AppView>();

/**
 * Prefetch a route chunk on hover/focus so switching views feels instant
 * without downloading non-active routes on initial load.
 */
export function preloadView(view: AppView): void {
    if (preloaded.has(view))
        return;
    preloaded.add(view);
    if (view === "statistics") {
        void import("./statistics/StatisticsDashboard");
    }
    else if (view === "forecasts") {
        void import("./forecasts/ForecastsView");
    }
    else {
        void import("./globe/components/GlobeRenderer");
    }
}

/** The browser tab and history title for each view (WCAG 2.4.2). */
export const VIEW_TITLE: Record<AppView, string> = {
    globe: "Globe · Radio Atlas",
    statistics: "Statistics · Radio Atlas",
    forecasts: "Forecasts · Radio Atlas",
};
