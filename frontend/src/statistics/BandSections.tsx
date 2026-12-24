import { memo, useCallback, useMemo } from "react";
import type { BandStatistics, StatisticsResolution } from "../api/statistics";
import type { Resource } from "./useStatistics";
import { bandActivitySeries, bandTotals, type BandTotal } from "./aggregate";
import { BarChart } from "./charts/BarChart";
import { ChartCard, DataTable } from "./charts/ChartCard";
import { LineChart } from "./charts/LineChart";
import { bandColor } from "./palette";
import { formatBucket, formatCount, formatSnr } from "./scale";

interface BandSectionsProps {
    bands: Resource<BandStatistics[]>;
    times: readonly number[];
    resolution: StatisticsResolution;
    scope: string;
}

const EMPTY_BANDS: BandStatistics[] = [];

export const BandSections = memo(function BandSections({ bands, times, resolution, scope }: BandSectionsProps) {
    const rows = bands.data ?? EMPTY_BANDS;
    const series = useMemo(() => bandActivitySeries(rows, times), [rows, times]);
    const totals = useMemo(() => bandTotals(rows), [rows]);
    const empty = bands.data === null ? "" : rows.length ? null : `No band activity in this range (${scope}).`;
    const perBucket = resolution === "hour" ? "per hour" : "per day";
    const formatTime = useCallback((time: number) => formatBucket(time, resolution), [resolution]);
    const lineSeries = useMemo(
        () => series.map((item) => ({ key: item.key, label: item.label, color: bandColor(item.key), values: item.points.map((point) => point.value) })),
        [series],
    );
    const barRows = useMemo(
        () => totals.map((total) => ({
            key: total.band,
            label: total.band,
            segments: [{ key: "observations", label: "Observations", value: total.observations, color: bandColor(total.band) }],
            details: [
                { key: "share", label: "Share of observations", value: `${Math.round(total.share * 100)}%` },
                { key: "snr", label: "Average SNR", value: formatSnr(total.averageSnrDb) },
            ],
        })),
        [totals],
    );

    return (
        <>
            <ChartCard
                id="band-activity"
                wide
                title="Band activity over time"
                subtitle={`Observations ${perBucket}, all modes combined · ${scope}`}
                legend={series.map((item) => ({ key: item.key, label: item.label, color: bandColor(item.key), shape: "line" }))}
                loading={bands.loading}
                error={bands.error}
                empty={empty}
                table={(
                    <DataTable
                        caption={`Observations ${perBucket} by band`}
                        rows={times.map((time, index) => ({ time, index }))}
                        rowKey={(row) => String(row.time)}
                        columns={[
                            { key: "time", label: "Bucket (UTC)", render: (row) => formatTime(row.time) },
                            ...series.map((item) => ({
                                key: item.key,
                                label: item.label,
                                numeric: true,
                                render: (row: { index: number }) => {
                                    const value = item.points[row.index].value;
                                    return value === null ? "—" : formatCount(value);
                                },
                            })),
                        ]}
                    />
                )}
            >
                <LineChart
                    label={`Observations ${perBucket} by band`}
                    times={times}
                    series={lineSeries}
                    formatTime={formatTime}
                    formatValue={formatCount}
                />
                <p className="chart-card__note">Gaps mark buckets with no reports on any band, usually an ingestion outage.</p>
            </ChartCard>

            <ChartCard
                id="band-totals"
                title="Busiest bands"
                subtitle={`Total observations and average SNR · ${scope}`}
                loading={bands.loading}
                error={bands.error}
                empty={empty}
                table={(
                    <DataTable<BandTotal>
                        caption="Observations and average SNR by band"
                        rows={totals}
                        rowKey={(row) => row.band}
                        columns={[
                            { key: "band", label: "Band", render: (row) => row.band },
                            { key: "observations", label: "Observations", numeric: true, render: (row) => formatCount(row.observations) },
                            { key: "share", label: "Share", numeric: true, render: (row) => `${Math.round(row.share * 100)}%` },
                            { key: "snr", label: "Average SNR", numeric: true, render: (row) => formatSnr(row.averageSnrDb) },
                        ]}
                    />
                )}
            >
                <BarChart
                    label="Observations by band"
                    formatValue={formatCount}
                    labelWidth={56}
                    rows={barRows}
                />
            </ChartCard>
        </>
    );
});
