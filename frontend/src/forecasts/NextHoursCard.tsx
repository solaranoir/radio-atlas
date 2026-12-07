import { hashForFilters, DEFAULT_FILTERS } from "./filters";
import { bestHours, formatPercent, formatUtcHour, probabilityColor } from "./presentation";
import { gridRows } from "./rows";
import { useBandForecasts } from "./useForecasts";
import "./forecasts.css";

const HOURS = 12;

/**
 * The globe's compact forecast: the next 12 hours for the band chosen in the
 * globe's filters, or each band's best hours. Forecasts have no geography,
 * so they sit beside the globe, never on it.
 */
export function NextHoursCard({ band, mode }: { band: string | null; mode: string | null }) {
    const forecasts = useBandForecasts(HOURS, mode ?? DEFAULT_FILTERS.mode);
    const rows = forecasts.data ? gridRows(forecasts.data, band ? [band] : []) : [];
    const link = hashForFilters({ ...DEFAULT_FILTERS, horizon: HOURS, bands: band ? [band] : [], mode: mode ?? DEFAULT_FILTERS.mode });

    return (
        <article className="info-card next-hours" aria-labelledby="next-hours-title" aria-busy={forecasts.loading}>
            <div className="info-card__eyebrow" id="next-hours-title">Next {HOURS} hours</div>
            {forecasts.error && <p className="next-hours__message" role="alert">{forecasts.error}</p>}
            {!forecasts.data && forecasts.loading && <p className="next-hours__message" role="status">Loading forecasts…</p>}
            {forecasts.data && rows.length === 0 && <p className="next-hours__message">No forecast for {band ?? "any band"} yet.</p>}
            {band && rows.map((row) => row.hours
                ? (
                    <div key={row.key}>
                        <div className="next-hours__label">{row.label}: {bestHours(row.hours)}</div>
                        <ol className="next-hours__strip" aria-label={`${row.label}, chance of opening by hour`}>
                            {row.hours.map((hour) => (
                                <li
                                    key={hour.start}
                                    className="next-hours__cell"
                                    style={{ background: probabilityColor(hour.opening_probability) }}
                                    title={`${formatUtcHour(hour.start)}: ${formatPercent(hour.opening_probability)}`}
                                    aria-label={`${formatUtcHour(hour.start)}: ${formatPercent(hour.opening_probability)}`}
                                />
                            ))}
                        </ol>
                    </div>
                )
                : <p key={row.key} className="next-hours__message">{row.label}: {row.message}</p>)}
            {!band && rows.length > 0 && (
                <dl className="info-card__details">
                    {rows.map((row) => (
                        <div key={row.key}>
                            <dt>{row.label}</dt>
                            <dd>{row.hours ? bestHours(row.hours) : "No forecast"}</dd>
                        </div>
                    ))}
                </dl>
            )}
            <a className="next-hours__link" href={link}>All forecasts</a>
        </article>
    );
}
