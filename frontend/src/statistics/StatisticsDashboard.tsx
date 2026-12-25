import { useMemo, useState } from "react";
import { AppNav } from "../AppNav";
import { CONTENT_ID } from "../SkipLink";
import { bandSummary, bucketTimes } from "./aggregate";
import { BandSections } from "./BandSections";
import { formatCorrelation } from "./correlation";
import { DashboardFilters } from "./DashboardFilters";
import { DEFAULT_FILTERS, solarMeasureLabel, statisticsQuery, type DashboardFilters as Filters } from "./filters";
import { formatBucket, formatCount, formatSnr } from "./scale";
import { SolarSection } from "./SolarSection";
import { StationSection } from "./StationSection";
import { useStatistics } from "./useStatistics";
import "./statistics.css";

const HOUR_MS = 3_600_000;

function StatTile({ label, value, detail }: { label: string; value: string; detail?: string }) {
    return (
        <div className="stat-tile">
            <dt className="stat-tile__label">{label}</dt>
            <dd className="stat-tile__value">{value}</dd>
            {detail && <dd className="stat-tile__detail">{detail}</dd>}
        </div>
    );
}

/** Computed statistics from the statistics API as charts, scoped by one filter row. */
export function StatisticsDashboard() {
    const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);
    const [now, setNow] = useState(() => Date.now());
    const query = useMemo(() => statisticsQuery(filters, now), [filters, now]);
    const data = useStatistics(query, filters.callsign, filters.solarMeasure);

    const resolution = query.resolution;
    const step = resolution === "hour" ? HOUR_MS : 24 * HOUR_MS;
    const times = useMemo(() => bucketTimes(query.start_time, query.end_time, step), [query.start_time, query.end_time, step]);
    const summary = useMemo(() => bandSummary(data.bands.data ?? []), [data.bands.data]);
    const scope = [filters.band ?? "all bands", filters.mode ?? "all modes"].join(", ");
    const lastBucket = Date.parse(query.end_time) - step;
    const rangeLabel = `${formatBucket(Date.parse(query.start_time), resolution)} to ${formatBucket(lastBucket, resolution)}`;
    const solarLabel = solarMeasureLabel(filters.solarMeasure);

    return (
        <main className="statistics-dashboard">
            <header className="statistics-dashboard__header">
                <div className="app-brand">
                    <div className="app-brand__title">SolaraSphere</div>
                    <div className="app-brand__subtitle">Radio Atlas</div>
                </div>
                <AppNav current="statistics" />
            </header>

            <div className="statistics-dashboard__content" id={CONTENT_ID} tabIndex={-1}>
                <div className="statistics-dashboard__intro">
                    <h1 className="statistics-dashboard__title">Statistics</h1>
                    <p className="statistics-dashboard__range" aria-live="polite">
                        {resolution === "hour" ? "Hourly" : "Daily"} buckets, {rangeLabel}
                    </p>
                </div>

                <DashboardFilters
                    filters={filters}
                    onChange={setFilters}
                    onRefresh={() => setNow(Date.now())}
                    today={new Date(now).toISOString().slice(0, 10)}
                />

                <dl className="stat-tiles" aria-busy={data.bands.loading || data.solar.loading}>
                    <StatTile label="Observations" value={data.bands.data ? formatCount(summary.observations) : "—"} detail={scope} />
                    <StatTile label="Busiest band" value={summary.busiestBand ?? "—"} />
                    <StatTile label="Average SNR" value={data.bands.data ? formatSnr(summary.averageSnrDb) : "—"} detail="Weighted by SNR samples" />
                    <StatTile
                        label={`Activity vs ${solarLabel}`}
                        value={data.solar.data ? `r ${formatCorrelation(data.solar.data.activity)}` : "—"}
                        detail={data.solar.data ? `${data.solar.data.activity.sample_count} paired buckets` : undefined}
                    />
                </dl>

                <div className="statistics-dashboard__grid">
                    <BandSections bands={data.bands} times={times} resolution={resolution} scope={scope} />
                    <StationSection stations={data.stations} callsign={filters.callsign} rangeLabel={rangeLabel} />
                    <SolarSection solar={data.solar} times={times} resolution={resolution} measure={filters.solarMeasure} scope={scope} />
                </div>
            </div>
        </main>
    );
}
