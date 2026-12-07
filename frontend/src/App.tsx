import { useAppView } from "./appView";
import { ForecastsView } from "./forecasts/ForecastsView";
import { GlobeRenderer } from "./globe/components/GlobeRenderer";
import { StatisticsDashboard } from "./statistics/StatisticsDashboard";

function App() {
    const view = useAppView();
    if (view === "statistics")
        return <StatisticsDashboard />;
    if (view === "forecasts")
        return <ForecastsView />;
    return <GlobeRenderer />;
}

export default App;
