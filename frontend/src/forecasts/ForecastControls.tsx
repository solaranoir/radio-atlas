import { useState, type FormEvent } from "react";
import { bandColor } from "../statistics/palette";
import { DIRECTIONS, HORIZONS, MODES, type ForecastFilters } from "./filters";

/** One row of controls above the charts; the URL follows them. */
export function ForecastControls({ filters, bands, onChange, callsignError }: {
    filters: ForecastFilters;
    /** Bands that have a row, in order, for the band chips. */
    bands: readonly string[];
    onChange: (filters: ForecastFilters) => void;
    callsignError: string | null;
}) {
    const [callsign, setCallsign] = useState(filters.callsign ?? "");
    const shown = new Set(filters.bands.length ? filters.bands : bands);

    function toggle(band: string) {
        const next = bands.filter((candidate) => candidate === band ? !shown.has(band) : shown.has(candidate));
        onChange({ ...filters, bands: next.length === bands.length ? [] : next });
    }

    function lookUp(event: FormEvent) {
        event.preventDefault();
        const normalized = callsign.trim().toUpperCase() || null;
        setCallsign(normalized ?? "");
        onChange({ ...filters, callsign: normalized });
    }

    return (
        <div className="dashboard-filters forecast-controls" role="group" aria-label="Forecast controls">
            <fieldset className="forecast-controls__set">
                <legend className="filter-control__label">Horizon</legend>
                <div className="segmented">
                    {HORIZONS.map((hours) => (
                        <button
                            key={hours}
                            type="button"
                            className="segmented__option"
                            aria-pressed={filters.horizon === hours}
                            onClick={() => onChange({ ...filters, horizon: hours })}
                        >
                            {hours}h
                        </button>
                    ))}
                </div>
            </fieldset>

            {bands.length > 1 && (
                <fieldset className="forecast-controls__set">
                    <legend className="filter-control__label">Bands</legend>
                    <div className="segmented">
                        {bands.map((band) => (
                            <button key={band} type="button" className="segmented__option" aria-pressed={shown.has(band)} onClick={() => toggle(band)}>
                                <span className="forecast-key" style={{ background: bandColor(band) }} aria-hidden="true" />
                                {band}
                            </button>
                        ))}
                    </div>
                </fieldset>
            )}

            <label className="filter-control" htmlFor="forecast-mode">
                <span className="filter-control__label">Mode</span>
                <select
                    id="forecast-mode"
                    className="filter-control__select"
                    value={filters.mode ?? "all"}
                    onChange={(event) => onChange({ ...filters, mode: event.target.value === "all" ? null : event.target.value })}
                >
                    {MODES.map((mode) => <option key={mode} value={mode}>{mode}</option>)}
                    <option value="all">All modes</option>
                </select>
            </label>

            <form className="dashboard-filters__callsign" onSubmit={lookUp} role="search" aria-label="Station forecast">
                <label className="filter-control" htmlFor="forecast-callsign">
                    <span className="filter-control__label">Station</span>
                    <input
                        id="forecast-callsign"
                        className="filter-control__select"
                        placeholder="Callsign"
                        value={callsign}
                        aria-invalid={callsignError ? true : undefined}
                        aria-describedby={callsignError ? "forecast-callsign-error" : undefined}
                        onChange={(event) => setCallsign(event.target.value)}
                    />
                </label>
                <label className="filter-control" htmlFor="forecast-direction">
                    <span className="filter-control__label">As</span>
                    <select
                        id="forecast-direction"
                        className="filter-control__select"
                        value={filters.direction}
                        onChange={(event) => onChange({ ...filters, direction: event.target.value as ForecastFilters["direction"] })}
                    >
                        {DIRECTIONS.map((direction) => <option key={direction} value={direction}>{direction === "sender" ? "Sender" : "Receiver"}</option>)}
                    </select>
                </label>
                <button type="submit" className="secondary-button">Look up</button>
                {filters.callsign && (
                    <button type="button" className="secondary-button" onClick={() => { setCallsign(""); onChange({ ...filters, callsign: null }); }}>
                        Clear
                    </button>
                )}
                {callsignError && <p id="forecast-callsign-error" className="forecast-controls__error" role="alert">{callsignError}</p>}
            </form>
        </div>
    );
}
