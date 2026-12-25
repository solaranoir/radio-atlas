import { lazy, Suspense, useEffect } from "react";
import { AppNav } from "./AppNav";
import { SkipLink } from "./SkipLink";
import { useAppMotion } from "./useAppMotion";
import { useAppView, VIEW_TITLE, type AppView } from "./appView";

const GlobeRenderer = lazy(() =>
    import("./globe/components/GlobeRenderer").then((module) => ({
        default: module.GlobeRenderer,
    })),
);

const StatisticsDashboard = lazy(() =>
    import("./statistics/StatisticsDashboard").then((module) => ({
        default: module.StatisticsDashboard,
    })),
);

const ForecastsView = lazy(() =>
    import("./forecasts/ForecastsView").then((module) => ({
        default: module.ForecastsView,
    })),
);

const VIEW_LABEL: Record<AppView, string> = {
    globe: "globe",
    statistics: "statistics dashboard",
    forecasts: "forecasts",
};

function ViewLoadingFallback({ view }: { view: AppView }) {
    return (
        <main className="app-loading">
            <header className="radio-atlas__header">
                <div className="app-brand">
                    <div className="app-brand__title">SolaraSphere</div>
                    <div className="app-brand__subtitle">Radio Atlas</div>
                </div>
                <AppNav current={view} />
            </header>
            <p className="app-loading__message" role="status">
                Loading {VIEW_LABEL[view]}…
            </p>
        </main>
    );
}

function App() {
    const view = useAppView();
    useEffect(() => { document.title = VIEW_TITLE[view]; }, [view]);
    useAppMotion();
    return (
        <>
            <SkipLink />
            <Suspense fallback={<ViewLoadingFallback view={view} />}>
                {view === "statistics"
                    ? <StatisticsDashboard />
                    : view === "forecasts"
                        ? <ForecastsView />
                        : <GlobeRenderer />}
            </Suspense>
        </>
    );
}

export default App;
