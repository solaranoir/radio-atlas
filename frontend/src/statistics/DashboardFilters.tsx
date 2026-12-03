import { useState, type FormEvent } from "react";
import { FilterSelect } from "../globe/components/FilterSelect";
import {
    DASHBOARD_BANDS,
    DASHBOARD_MODES,
    RANGE_PRESETS,
    SOLAR_MEASURES,
    normalizeCallsign,
    type DashboardFilters as Filters,
    type RangePreset,
    type SolarMeasure,
} from "./filters";

interface DashboardFiltersProps {
    filters: Filters;
    onChange: (filters: Filters) => void;
    onRefresh: () => void;
    /** Latest selectable end day (today, UTC). */
    today: string;
}

/** One row of controls above the charts; every chart below follows them. */
export function DashboardFilters({ filters, onChange, onRefresh, today }: DashboardFiltersProps) {
    const [callsign, setCallsign] = useState(filters.callsign ?? "");

    function applyCallsign(event: FormEvent) {
        event.preventDefault();
        const normalized = normalizeCallsign(callsign);
        setCallsign(normalized ?? "");
        onChange({ ...filters, callsign: normalized });
    }

    return (
        <div className="dashboard-filters" role="group" aria-label="Dashboard filters">
            <label className="filter-control" htmlFor="dashboard-range">
                <span className="filter-control__label">Time range</span>
                <select
                    id="dashboard-range"
                    className="filter-control__select"
                    value={filters.range}
                    onChange={(event) => onChange({ ...filters, range: event.target.value as RangePreset })}
                >
                    {RANGE_PRESETS.map((preset) => <option key={preset.value} value={preset.value}>{preset.label}</option>)}
                </select>
            </label>

            <label className="filter-control" htmlFor="dashboard-end">
                <span className="filter-control__label">Ending (UTC day)</span>
                <input
                    id="dashboard-end"
                    type="date"
                    className="filter-control__select"
                    max={today}
                    value={filters.endDate ?? ""}
                    onChange={(event) => onChange({ ...filters, endDate: event.target.value || null })}
                />
            </label>

            <FilterSelect
                id="dashboard-band"
                label="Band"
                value={filters.band ?? ""}
                options={DASHBOARD_BANDS}
                allLabel="All bands"
                onChange={(band) => onChange({ ...filters, band: band || null })}
            />

            <FilterSelect
                id="dashboard-mode"
                label="Mode"
                value={filters.mode ?? ""}
                options={DASHBOARD_MODES}
                allLabel="All modes"
                onChange={(mode) => onChange({ ...filters, mode: mode || null })}
            />

            <label className="filter-control" htmlFor="dashboard-solar">
                <span className="filter-control__label">Solar measure</span>
                <select
                    id="dashboard-solar"
                    className="filter-control__select"
                    value={filters.solarMeasure}
                    onChange={(event) => onChange({ ...filters, solarMeasure: event.target.value as SolarMeasure })}
                >
                    {SOLAR_MEASURES.map((measure) => <option key={measure.value} value={measure.value}>{measure.label}</option>)}
                </select>
            </label>

            <form className="dashboard-filters__callsign" onSubmit={applyCallsign} role="search" aria-label="Station lookup">
                <label className="filter-control" htmlFor="dashboard-callsign">
                    <span className="filter-control__label">Station</span>
                    <input
                        id="dashboard-callsign"
                        className="filter-control__select"
                        placeholder="Busiest stations"
                        autoComplete="off"
                        spellCheck={false}
                        value={callsign}
                        onChange={(event) => setCallsign(event.target.value)}
                    />
                </label>
                <button type="submit" className="secondary-button">Show</button>
                {filters.callsign && (
                    <button
                        type="button"
                        className="secondary-button"
                        onClick={() => {
                            setCallsign("");
                            onChange({ ...filters, callsign: null });
                        }}
                    >
                        Clear
                    </button>
                )}
            </form>

            <button type="button" className="secondary-button dashboard-filters__refresh" onClick={onRefresh}>
                Refresh
            </button>
        </div>
    );
}
