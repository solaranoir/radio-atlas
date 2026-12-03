import { useSyncExternalStore } from "react";

export type AppView = "globe" | "statistics";

export const VIEW_HASH: Record<AppView, string> = {
    globe: "#/",
    statistics: "#/statistics",
};

export function viewForHash(hash: string): AppView {
    return hash.replace(/^#\/?/, "").split(/[/?]/)[0] === "statistics" ? "statistics" : "globe";
}

function subscribe(onChange: () => void): () => void {
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
}

/** The view named by the URL hash, so views can be linked and use Back. */
export function useAppView(): AppView {
    return useSyncExternalStore(subscribe, () => viewForHash(window.location.hash), () => "globe");
}
