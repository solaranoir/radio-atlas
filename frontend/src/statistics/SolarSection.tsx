import { memo, useCallback, useMemo } from "react";
import type { SolarCorrelation, SolarCorrelationPoint, StatisticsResolution } from "../api/statistics";
import type { Resource } from "./useStatistics";
import { ChartCard, DataTable } from "./charts/ChartCard";
import { LineChart } from "./charts/LineChart";
import { ScatterChart } from "./charts/ScatterChart";
import { describeCorrelation } from "./correlation";
import { solarMeasureLabel } from "./filters";
import { SERIES_COLORS } from "./palette";
import { formatBucket, formatCount, formatNumber, formatSnr } from "./scale";

interface SolarSectionProps {
    solar: Resource<SolarCorrelation>;
    times: readonly number[];
    resolution: StatisticsResolution;
    measure: string;
    scope: string;
}

const SOLAR_COLOR = SERIES_COLORS[3];
const ACTIVITY_COLOR = SERIES_COLORS[0];
const EMPTY_POINTS: SolarCorrelationPoint[] = [];

/**
 * Solar measure and radio activity as two charts on a shared time axis
 * (small multiples, never one chart with two y scales), then the paired
 * buckets as a scatter with Pearson r in words.
 */
export const SolarSection = memo(function SolarSection({ solar, times, resolution, measure, scope }: SolarSectionProps) {
    const label = solarMeasureLabel(measure);
    const points = solar.data?.points ?? EMPTY_POINTS;
    const empty = solar.data === null
        ? ""
        : points.length ? null : `No buckets in this range have both ${label} readings and radio activity (${scope}).`;
    const byTime = useMemo(() => new Map(points.map((point) => [Date.parse(point.bucket_start), point])), [points]);
    const formatTime = useCallback((time: number) => formatBucket(time, resolution), [resolution]);
    const perBucket = resolution === "hour" ? "hourly" : "daily";

    const solarSeries = useMemo(
        () => [{ key: "solar", label, color: SOLAR_COLOR, values: times.map((time) => byTime.get(time)?.solar_value ?? null) }],
        [label, times, byTime],
    );
    const activitySeries = useMemo(
        () => [{ key: "observations", label: "Observations", color: ACTIVITY_COLOR, values: times.map((time) => byTime.get(time)?.observation_count ?? null) }],
        [times, byTime],
    );
    const scatterPoints = useMemo(
        () => points.map((point) => ({
            key: point.bucket_start,
            x: point.solar_value,
            y: point.observation_count,
            title: formatTime(Date.parse(point.bucket_start)),
            rows: [
                { key: "observations", label: "Observations", value: formatCount(point.observation_count) },
                { key: "solar", label, value: formatNumber(point.solar_value) },
                { key: "snr", label: "Average SNR", value: formatSnr(point.average_snr_db) },
            ],
        })),
        [points, formatTime, label],
    );

    const table = (
        <DataTable<SolarCorrelationPoint>
            caption={`${label} and radio activity by bucket`}
            rows={points}
            rowKey={(row) => row.bucket_start}
            columns={[
                { key: "time", label: "Bucket (UTC)", render: (row) => formatTime(Date.parse(row.bucket_start)) },
                { key: "solar", label: label, numeric: true, render: (row) => formatNumber(row.solar_value) },
                { key: "observations", label: "Observations", numeric: true, render: (row) => formatCount(row.observation_count) },
                { key: "snr", label: "Average SNR", numeric: true, render: (row) => formatSnr(row.average_snr_db) },
            ]}
        />
    );

    return (
        <>
            <ChartCard
                id="solar-timeline"
                wide
                title={`${label} and radio activity`}
                subtitle={`${perBucket[0].toUpperCase()}${perBucket.slice(1)} averages for buckets with both readings · ${scope}`}
                loading={solar.loading}
                error={solar.error}
                empty={empty}
                table={table}
            >
                <h3 className="chart-card__panel-title">{label}</h3>
                <LineChart
                    label={`${label}, ${perBucket} average`}
                    times={times}
                    series={solarSeries}
                    formatTime={formatTime}
                    formatValue={formatNumber}
                    height={150}
                    zeroBased={measure === "kp_index"}
                />
                <h3 className="chart-card__panel-title">Radio observations</h3>
                <LineChart
                    label={`Radio observations ${resolution === "hour" ? "per hour" : "per day"}`}
                    times={times}
                    series={activitySeries}
                    formatTime={formatTime}
                    formatValue={formatCount}
                    height={150}
                />
            </ChartCard>

            <ChartCard
                id="solar-correlation"
                wide
                title={`Does ${label} track radio activity?`}
                subtitle={solar.data && (
                    <>
                        <span>Activity: {describeCorrelation(solar.data.activity)}</span>
                        <br />
                        <span>Signal quality (SNR): {describeCorrelation(solar.data.signal_quality)}</span>
                    </>
                )}
                loading={solar.loading}
                error={solar.error}
                empty={empty}
                table={table}
            >
                <ScatterChart
                    label={`${label} against radio observations, one dot per bucket`}
                    xLabel={label}
                    yLabel="Observations"
                    color={ACTIVITY_COLOR}
                    points={scatterPoints}
                />
                <p className="chart-card__note">
                    Correlation is not causation: band openings also follow time of day and season, which a short range cannot separate from solar effects.
                </p>
            </ChartCard>
        </>
    );
});
