import { useAppView } from "./appView";
import { GlobeRenderer } from "./globe/components/GlobeRenderer";
import { StatisticsDashboard } from "./statistics/StatisticsDashboard";

function App() {
    return useAppView() === "statistics" ? <StatisticsDashboard /> : <GlobeRenderer />;
}

export default App;
