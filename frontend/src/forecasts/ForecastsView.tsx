import { lazy, Suspense, useMemo, useState, useSyncExternalStore } from "react";
import type { Forecast, Forecasts } from "../api/forecasts";
import { AppNav } from "../AppNav";
import { CONTENT_ID } from "../SkipLink";
import { bandColor, SERIES_COLORS } from "../statistics/palette";
import { ChartCard, DataTable } from "../statistics/charts/ChartCard";
import { ConfidenceLegend } from "./ConfidenceStrip";
import { ForecastControls } from "./ForecastControls";
import { ForecastDetail } from "./ForecastDetail";
import { filtersFromHash, hashForFilters, type ForecastFilters } from "./filters";
import { bestHours, formatUtcHour, PROBABILITY_LABELS, PROBABILITY_STEPS } from "./presentation";
import { ProbabilityGrid } from "./ProbabilityGrid";
import { bandsIn, gridRows, targetKey } from "./rows";
import { useBandForecasts, useStationForecast } from "./useForecasts";
import "../statistics/statistics.css";
import "./forecasts.css";

const BandActivityForecast = lazy(() =>
    import("./BandActivityForecast").then((module) => ({
        default: module.BandActivityForecast,
    })),
);

function subscribe(onChange: () => void): () => void {
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
}

function useFilters(): [ForecastFilters, (filters: ForecastFilters) => void] {
    const hash = useSyncExternalStore(subscribe, () => window.location.hash, () => "");
    const filters = useMemo(() => filtersFromHash(hash), [hash]);
    return [filters, (next) => { window.location.hash = hashForFilters(next); }];
}

function ProbabilityLegend() {
    return (
        <div className="forecast-legend">
            <span className="forecast-legend__title">Chance of opening</span>
            <ul className="forecast-legend__ramp" aria-label="Chance of opening">
                {PROBABILITY_STEPS.map((color, index) => (
                    <li key={color}><span className="forecast-legend__swatch" style={{ background: color }} aria-hidden="true" />{PROBABILITY_LABELS[index]}</li>
                ))}
            </ul>
            <span className="forecast-legend__title">Confidence</span>
            <ConfidenceLegend />
        </div>
    );
}

function OverviewTable({ forecasts }: { forecasts: readonly Forecast[] }) {
    return (
        <DataTable
            caption="Best hours by band"
            columns={[
                { key: "band", label: "Band", render: (forecast) => forecast.target.label },
                { key: "best", label: "Best hours", render: (forecast) => bestHours(forecast.hours) },
                { key: "open", label: "What open means", render: (forecast) => forecast.opening_description },
            ]}
            rows={forecasts}
            rowKey={(forecast) => targetKey(forecast.target)}
        />
    );
}

function subtitle(data: Forecasts | null, horizon: number): string {
    const first = data?.forecasts[0];
    if (!first)
        return `Next ${horizon} hours · updated hourly`;
    return `Next ${horizon} hours from ${formatUtcHour(first.hours[0]?.start ?? first.issued_at)} · data through ${formatUtcHour(first.data_through)} · updated hourly`;
}

/** Forecasts for every band heard recently, and for one station on request. */
export function ForecastsView() {
    const [filters, setFilters] = useFilters();
    const bands = useBandForecasts(filters.horizon, filters.mode);
    const station = useStationForecast(filters.horizon, filters.callsign, filters.direction);
    const [picked, setPicked] = useState<string | null>(null);
    const [now] = useState(() => Date.now());

    const rows = bands.data ? gridRows(bands.data, filters.bands) : [];
    const shownForecasts = (bands.data?.forecasts ?? []).filter((forecast) => rows.some((row) => row.key === targetKey(forecast.target)));
    const firstForecast = rows.find((row) => row.hours)?.key ?? null;
    const selectedKey = picked && rows.some((row) => row.key === picked && row.hours) ? picked : firstForecast;
    const selected = shownForecasts.find((forecast) => targetKey(forecast.target) === selectedKey) ?? null;
    const stationForecast = station.data?.forecasts[0] ?? null;
    const stationUnavailable = station.data?.unavailable[0] ?? null;
    const stale = bands.data?.forecasts[0] ? Date.parse(bands.data.forecasts[0].expires_at) < now : false;
    const callsignError = station.errorCode === "validation_error" || station.errorCode === "invalid_callsign" ? station.error : null;
    const nothing = bands.data !== null && bands.data.forecasts.length === 0;

    return (
        <main className="statistics-dashboard forecasts-view">
            <header className="statistics-dashboard__header">
                <div className="app-brand">
                    <div className="app-brand__title">SolaraSphere</div>
                    <div className="app-brand__subtitle">Radio Atlas</div>
                </div>
                <AppNav current="forecasts" />
            </header>

            <div className="statistics-dashboard__content" id={CONTENT_ID} tabIndex={-1}>
                <div className="statistics-dashboard__intro">
                    <h1 className="statistics-dashboard__title">Forecasts</h1>
                    <p className={stale ? "statistics-dashboard__range is-stale" : "statistics-dashboard__range"} aria-live="polite">
                        {subtitle(bands.data, filters.horizon)}
                        {stale && <span className="forecast-stale"><span aria-hidden="true">⚠</span> stale</span>}
                    </p>
                </div>

                <ForecastControls filters={filters} bands={bandsIn(bands.data)} onChange={setFilters} callsignError={callsignError} />

                {filters.callsign && (
                    <section className="forecast-station" aria-label={`Station ${filters.callsign}`} aria-busy={station.loading}>
                        {station.loading && !station.data && <p className="chart-card__message" role="status">Loading {filters.callsign}…</p>}
                        {station.error && !callsignError && <StationError message={station.error} onRetry={station.retry} />}
                        {stationUnavailable && !station.loading && <p className="chart-card__message">No forecast for {stationUnavailable.target.label}: {stationUnavailable.message}</p>}
                        {stationForecast && <ForecastDetail forecast={stationForecast} color={SERIES_COLORS[0]} loading={station.loading} />}
                    </section>
                )}

                <ChartCard
                    id="forecast-overview"
                    title="Chance of opening, by band and hour"
                    subtitle={'"Open" is relative to each band\'s own typical daily peak. Select a band for its detail.'}
                    loading={bands.loading}
                    error={bands.error}
                    empty={rows.length ? null : "No forecasts to show."}
                    table={<OverviewTable forecasts={shownForecasts} />}
                    wide
                >
                    {rows.length > 0 && (
                        <>
                            <ProbabilityGrid rows={rows} selected={selectedKey} onSelect={setPicked} />
                            <ProbabilityLegend />
                        </>
                    )}
                </ChartCard>
                {bands.error && <button type="button" className="secondary-button forecast-retry" onClick={bands.retry}>Retry</button>}
                {nothing && !bands.loading && (
                    <p className="chart-card__message">No band can be forecast yet. Forecasts need about a month of history; each band's reason is listed above.</p>
                )}

                {shownForecasts.length > 0 && (
                    <Suspense fallback={<p className="chart-card__message" role="status">Loading band activity forecast…</p>}>
                        <BandActivityForecast forecasts={shownForecasts} loading={bands.loading} />
                    </Suspense>
                )}

                {selected && <ForecastDetail forecast={selected} color={bandColor(selected.target.band ?? "")} loading={bands.loading} />}
            </div>
        </main>
    );
}

function StationError({ message, onRetry }: { message: string; onRetry: () => void }) {
    return (
        <p className="chart-card__message chart-card__message--error" role="alert">
            {message} <button type="button" className="secondary-button" onClick={onRetry}>Retry</button>
        </p>
    );
}
