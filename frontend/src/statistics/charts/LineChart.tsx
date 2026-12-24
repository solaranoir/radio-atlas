import { memo, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { formatAxisNumber, formatTimeTick, linearScale, niceTicks, timeTicks } from "../scale";
import { ChartTooltip } from "./ChartCard";
import { useElementWidth } from "./useElementWidth";

export interface LineSeries {
    key: string;
    label: string;
    color: string;
    values: readonly (number | null)[];
}

interface LineChartProps {
    label: string;
    times: readonly number[];
    series: readonly LineSeries[];
    formatTime: (time: number) => string;
    formatValue: (value: number) => string;
    height?: number;
    /** Start the y axis at zero (counts) or fit the data (Kp, SNR). */
    zeroBased?: boolean;
}

const MARGIN = { top: 12, right: 16, bottom: 28, left: 48 };

/** Split a series at nulls so a gap is drawn as a gap. */
function segments(values: readonly (number | null)[]): { index: number; value: number }[][] {
    const runs: { index: number; value: number }[][] = [];
    let run: { index: number; value: number }[] = [];
    values.forEach((value, index) => {
        if (value === null) {
            if (run.length)
                runs.push(run);
            run = [];
        }
        else {
            run.push({ index, value });
        }
    });
    if (run.length)
        runs.push(run);
    return runs;
}

/** Binary search for the index in ascending ``times`` closest to ``target``. */
function nearestTimeIndex(times: readonly number[], target: number): number {
    const last = times.length - 1;
    if (last <= 0 || target <= times[0])
        return 0;
    if (target >= times[last])
        return last;
    let low = 0;
    let high = last;
    while (low < high) {
        const mid = (low + high) >> 1;
        if (times[mid] < target)
            low = mid + 1;
        else
            high = mid;
    }
    return Math.abs(times[low] - target) < Math.abs(times[low - 1] - target) ? low : low - 1;
}

/**
 * Multi-series time line chart on one y axis. A crosshair snaps to the
 * nearest bucket and the tooltip lists every series there. Focus the plot and
 * use the arrow keys (Home/End) to step through buckets without a pointer.
 */
export const LineChart = memo(function LineChart({ label, times, series, formatTime, formatValue, height = 220, zeroBased = true }: LineChartProps) {
    const [container, width] = useElementWidth<HTMLDivElement>();
    const [active, setActive] = useState<number | null>(null);
    const cachedLeft = useRef<number | null>(null);

    const layout = useMemo(() => {
        let min = Infinity;
        let max = -Infinity;
        for (const item of series) {
            for (const value of item.values) {
                if (value !== null) {
                    if (value < min) min = value;
                    if (value > max) max = value;
                }
            }
        }
        if (min === Infinity) {
            min = 0;
            max = 1;
        }
        const ticks = niceTicks(zeroBased ? Math.min(0, min) : min, max);
        const plotWidth = Math.max(width - MARGIN.left - MARGIN.right, 1);
        const plotHeight = height - MARGIN.top - MARGIN.bottom;
        const start = times[0] ?? 0;
        const end = times[times.length - 1] ?? 1;
        const x = linearScale(start, end, MARGIN.left, MARGIN.left + plotWidth);
        const y = linearScale(ticks[0], ticks[ticks.length - 1], MARGIN.top + plotHeight, MARGIN.top);
        const xTicks = timeTicks(start, end, Math.max(2, Math.floor(plotWidth / 90)));
        const paths = series.map((item) => ({
            key: item.key,
            color: item.color,
            runs: segments(item.values).map((run) => ({
                key: `${item.key}-${run[0].index}`,
                single: run.length === 1 ? { cx: x(times[run[0].index]), cy: y(run[0].value) } : null,
                points: run.length > 1 ? run.map((point) => `${x(times[point.index])},${y(point.value)}`).join(" ") : "",
            })),
        }));
        return { ticks, plotWidth, plotHeight, start, end, x, y, xTicks, paths };
    }, [series, times, width, height, zeroBased]);

    const { ticks, plotWidth, plotHeight, start, end, x, y, xTicks, paths } = layout;

    function onPointerEnter(event: PointerEvent<SVGSVGElement>) {
        cachedLeft.current = event.currentTarget.getBoundingClientRect().left;
    }

    function onPointerMove(event: PointerEvent<SVGSVGElement>) {
        const left = cachedLeft.current ?? event.currentTarget.getBoundingClientRect().left;
        cachedLeft.current = left;
        const time = start + ((event.clientX - left - MARGIN.left) / plotWidth) * (end - start);
        const next = nearestTimeIndex(times, time);
        setActive((previous) => (previous === next ? previous : next));
    }

    function onPointerLeave() {
        cachedLeft.current = null;
        setActive(null);
    }

    function onKeyDown(event: KeyboardEvent<SVGSVGElement>) {
        const last = times.length - 1;
        const current = active ?? -1;
        const next = { ArrowRight: Math.min(current + 1, last), ArrowLeft: Math.max(current - 1, 0), Home: 0, End: last }[event.key];
        if (next === undefined)
            return;
        event.preventDefault();
        setActive(next);
    }

    const activeTime = active !== null ? times[active] : null;

    return (
        <div className="chart" ref={container}>
            <svg
                width={width}
                height={height}
                role="img"
                aria-label={`${label}. Focus and use the arrow keys to read values, or show the table.`}
                tabIndex={0}
                onPointerEnter={onPointerEnter}
                onPointerMove={onPointerMove}
                onPointerLeave={onPointerLeave}
                onKeyDown={onKeyDown}
                onBlur={() => setActive(null)}
                className="chart__svg"
            >
                {ticks.map((tick) => (
                    <g key={tick}>
                        <line className={tick === 0 ? "chart__baseline" : "chart__grid"} x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={y(tick)} y2={y(tick)} />
                        <text className="chart__tick" x={MARGIN.left - 8} y={y(tick)} textAnchor="end" dominantBaseline="middle">
                            {formatAxisNumber(tick, ticks[ticks.length - 1])}
                        </text>
                    </g>
                ))}
                {xTicks.map((tick) => (
                    <text key={tick} className="chart__tick" x={x(tick)} y={height - 8} textAnchor="middle">
                        {formatTimeTick(tick, end - start)}
                    </text>
                ))}
                {paths.map((item) => item.runs.map((run) => run.single
                    ? <circle key={run.key} cx={run.single.cx} cy={run.single.cy} r={2} fill={item.color} />
                    : (
                        <polyline
                            key={run.key}
                            className="chart__line"
                            stroke={item.color}
                            points={run.points}
                        />
                    )))}
                {activeTime !== null && (
                    <g aria-hidden="true">
                        <line className="chart__crosshair" x1={x(activeTime)} x2={x(activeTime)} y1={MARGIN.top} y2={MARGIN.top + plotHeight} />
                        {series.map((item) => {
                            const value = item.values[active!];
                            return value === null ? null : <circle key={item.key} className="chart__marker" cx={x(activeTime)} cy={y(value)} r={4} fill={item.color} />;
                        })}
                    </g>
                )}
            </svg>
            {activeTime !== null && (
                <ChartTooltip
                    title={formatTime(activeTime)}
                    x={x(activeTime)}
                    y={MARGIN.top}
                    width={width}
                    rows={series.map((item) => {
                        const value = item.values[active!];
                        return { key: item.key, label: item.label, color: item.color, value: value === null ? "No data" : formatValue(value) };
                    })}
                />
            )}
        </div>
    );
});
