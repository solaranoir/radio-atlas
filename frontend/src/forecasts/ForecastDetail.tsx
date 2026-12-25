import type { Forecast, ForecastHour } from "../api/forecasts";
import { ChartCard, DataTable, type TableColumn } from "../statistics/charts/ChartCard";
import { ProbabilityColumns } from "./ProbabilityColumns";
import { CONFIDENCE_LABEL, formatPercent, formatReports, formatUtcHour } from "./presentation";
import { ReportsChart } from "./ReportsChart";

const COLUMNS: readonly TableColumn<ForecastHour>[] = [
    { key: "hour", label: "Hour (UTC)", render: (hour) => formatUtcHour(hour.start) },
    { key: "chance", label: "Chance of opening", numeric: true, render: (hour) => formatPercent(hour.opening_probability) },
    { key: "expected", label: "Expected reports", numeric: true, render: (hour) => hour.activity ? formatReports(hour.activity.expected) : "—" },
    {
        key: "range",
        label: "Range",
        numeric: true,
        render: (hour) => hour.activity ? `${formatReports(hour.activity.lower)}–${formatReports(hour.activity.upper)}` : "—",
    },
    { key: "confidence", label: "Confidence", render: (hour) => CONFIDENCE_LABEL[hour.confidence.level] },
    { key: "reason", label: "Why", render: (hour) => hour.confidence.reasons.join(" ") || "—" },
];

function HoursTable({ forecast }: { forecast: Forecast }) {
    return <DataTable caption={`${forecast.target.label} forecast by hour`} columns={COLUMNS} rows={forecast.hours} rowKey={(hour) => hour.start} />;
}

function issued(iso: string): string {
    return `${new Date(iso).toISOString().slice(11, 16)} UTC`;
}

/** One target's forecast: what "open" means, chance by hour, reports with range, and how it was made. */
export function ForecastDetail({ forecast, color, loading }: { forecast: Forecast; color: string; loading: boolean }) {
    const label = forecast.target.label;
    const coverage = forecast.hours.find((hour) => hour.activity)?.activity?.coverage;
    const id = label.replace(/\W+/g, "-").toLowerCase();
    return (
        <section className="forecast-detail" aria-labelledby={`forecast-detail-${id}`}>
            <h2 id={`forecast-detail-${id}`} className="forecast-detail__title">{label}</h2>
            <p className="forecast-detail__opening">{forecast.opening_description}</p>
            <div className="statistics-dashboard__grid">
                <ChartCard
                    id={`forecast-chance-${id}`}
                    title="Chance of opening, by hour"
                    headingLevel={3}
                    subtitle="Dashed line: 50%. Line under each hour: confidence."
                    loading={loading}
                    error={null}
                    empty={null}
                    table={<HoursTable forecast={forecast} />}
                >
                    <ProbabilityColumns label={`${label}: chance of opening by hour`} hours={forecast.hours} color={color} />
                </ChartCard>
                <ChartCard
                    id={`forecast-reports-${id}`}
                    title="Expected reports, with range"
                    headingLevel={3}
                    subtitle={coverage
                        ? `Shaded: the range holds ${formatPercent(coverage)} of outcomes. Dashed: "open".`
                        : "This forecast has no range."}
                    loading={loading}
                    error={null}
                    empty={forecast.hours.some((hour) => hour.activity) ? null : "This model doesn't estimate reports, only the chance of opening."}
                    table={<HoursTable forecast={forecast} />}
                >
                    <ReportsChart label={`${label}: expected reports by hour`} hours={forecast.hours} color={color} threshold={forecast.opening_threshold} />
                </ChartCard>
            </div>
            <div className="forecast-detail__method">
                <h3 className="forecast-detail__method-title">How this was made</h3>
                <ul>
                    {forecast.method_notes.map((note) => <li key={note}>{note}</li>)}
                </ul>
                <p>Model {forecast.model.name} {forecast.model.version} · issued {issued(forecast.issued_at)}</p>
            </div>
        </section>
    );
}
