import { preloadView, VIEW_HASH, type AppView } from "./appView";

/** Switch between the globe, the statistics dashboard and forecasts. */
export function AppNav({ current }: { current: AppView }) {
    return (
        <nav className="app-nav" aria-label="Views">
            <a
                className="app-nav__link"
                href={VIEW_HASH.globe}
                aria-current={current === "globe" ? "page" : undefined}
                onMouseEnter={() => preloadView("globe")}
                onFocus={() => preloadView("globe")}
            >
                Globe
            </a>
            <a
                className="app-nav__link"
                href={VIEW_HASH.statistics}
                aria-current={current === "statistics" ? "page" : undefined}
                onMouseEnter={() => preloadView("statistics")}
                onFocus={() => preloadView("statistics")}
            >
                Statistics
            </a>
            <a
                className="app-nav__link"
                href={VIEW_HASH.forecasts}
                aria-current={current === "forecasts" ? "page" : undefined}
                onMouseEnter={() => preloadView("forecasts")}
                onFocus={() => preloadView("forecasts")}
            >
                Forecasts
            </a>
        </nav>
    );
}
