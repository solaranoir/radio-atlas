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
