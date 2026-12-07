import type { Forecast } from "../api/forecasts";
import { ChartCard, DataTable } from "../statistics/charts/ChartCard";
import { LineChart } from "../statistics/charts/LineChart";
import { bandColor } from "../statistics/palette";
import { formatCount } from "../statistics/scale";
import { bandSeries } from "./rows";
import { formatUtcHour } from "./presentation";

const hourLabel = (time: number) => formatUtcHour(new Date(time).toISOString());

/**
 * Expected reports per band over the forecast hours: the forecast
 * counterpart of Statistics' "Band activity over time", in the same band
 * colours, so past and expected activity read the same way.
 */
export function BandActivityForecast({ forecasts, loading }: { forecasts: readonly Forecast[]; loading: boolean }) {
    const { times, series } = bandSeries(forecasts);
    const lines = series.map((item) => ({ ...item, color: bandColor(item.key) }));
    return (
        <ChartCard
            id="forecast-band-activity"
            wide
            title="Expected reports by band"
            subtitle="Each band's expected reports per hour, all shown modes combined. Same colours as Statistics."
            legend={lines.map((item) => ({ key: item.key, label: item.label, color: item.color, shape: "line" }))}
            loading={loading}
            error={null}
            empty={lines.length ? null : "No band has an estimate of reports."}
            table={(
                <DataTable
                    caption="Expected reports per hour by band"
                    rows={times.map((time, index) => ({ time, index }))}
                    rowKey={(row) => String(row.time)}
                    columns={[
                        { key: "time", label: "Hour (UTC)", render: (row) => hourLabel(row.time) },
                        ...lines.map((item) => ({
                            key: item.key,
                            label: item.label,
                            numeric: true,
                            render: (row: { index: number }) => {
                                const value = item.values[row.index];
                                return value === null ? "—" : formatCount(value);
                            },
                        })),
                    ]}
                />
            )}
        >
            <LineChart label="Expected reports per hour by band" times={times} series={lines} formatTime={hourLabel} formatValue={formatCount} />
            <p className="chart-card__note">Gaps mark hours a model gave no estimate for.</p>
        </ChartCard>
    );
}
