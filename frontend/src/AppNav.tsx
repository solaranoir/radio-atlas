import { VIEW_HASH, type AppView } from "./appView";

/** Switch between the globe and the statistics dashboard. */
export function AppNav({ current }: { current: AppView }) {
    return (
        <nav className="app-nav" aria-label="Views">
            <a className="app-nav__link" href={VIEW_HASH.globe} aria-current={current === "globe" ? "page" : undefined}>Globe</a>
            <a className="app-nav__link" href={VIEW_HASH.statistics} aria-current={current === "statistics" ? "page" : undefined}>Statistics</a>
        </nav>
    );
}
