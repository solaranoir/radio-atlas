import { useState, type KeyboardEvent, type PointerEvent } from "react";
import type { ForecastHour } from "../api/forecasts";
import { formatAxisNumber, linearScale, niceTicks } from "../statistics/scale";
import { useElementWidth } from "../statistics/charts/useElementWidth";
import { HourTooltip } from "./HourTooltip";
import { utcHour } from "./presentation";

const MARGIN = { top: 12, right: 44, bottom: 28, left: 52 };
const HEIGHT = 220;

/** Consecutive hours that have an activity interval. */
function runs(hours: readonly ForecastHour[]): number[][] {
    const result: number[][] = [];
    let run: number[] = [];
    hours.forEach((hour, index) => {
        if (hour.activity)
            run.push(index);
        else if (run.length) {
            result.push(run);
            run = [];
        }
    });
    if (run.length)
        result.push(run);
    return result;
}

/**
 * Expected reports per hour (2px line), the stated range as a shaded area
 * behind it, and the band's "open" threshold as a dashed reference line.
 * One y axis: reports in the hour.
 */
export function ReportsChart({ label, hours, color, threshold }: {
    label: string;
    hours: readonly ForecastHour[];
    color: string;
    threshold: number | null;
}) {
    const [container, width] = useElementWidth<HTMLDivElement>();
    const [active, setActive] = useState<number | null>(null);
    const plotWidth = Math.max(width - MARGIN.left - MARGIN.right, 1);
    const plotHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
    const top = Math.max(threshold ?? 0, ...hours.map((hour) => hour.activity?.upper ?? 0), 1);
    const ticks = niceTicks(0, top);
    const axisMax = ticks[ticks.length - 1];
    const x = linearScale(0, Math.max(hours.length - 1, 1), MARGIN.left, MARGIN.left + plotWidth);
    const y = linearScale(0, axisMax, MARGIN.top + plotHeight, MARGIN.top);
    const every = hours.length > 24 ? 6 : 3;

    function onPointerMove(event: PointerEvent<SVGSVGElement>) {
        const offset = event.clientX - event.currentTarget.getBoundingClientRect().left - MARGIN.left;
        const index = Math.round((offset / plotWidth) * (hours.length - 1));
        setActive(Math.min(Math.max(index, 0), hours.length - 1));
    }

    function onKeyDown(event: KeyboardEvent<SVGSVGElement>) {
        const last = hours.length - 1;
        const current = active ?? -1;
        const next = { ArrowRight: Math.min(current + 1, last), ArrowLeft: Math.max(current - 1, 0), Home: 0, End: last }[event.key];
        if (next === undefined)
            return;
        event.preventDefault();
        setActive(next);
    }

    const activeHour = active !== null ? hours[active] : undefined;

    return (
        <div className="chart" ref={container}>
            <svg
                width={width}
                height={HEIGHT}
                className="chart__svg"
                role="img"
                aria-label={`${label}. Focus and use the arrow keys to read each hour, or show the table.`}
                tabIndex={0}
                onPointerMove={onPointerMove}
                onPointerLeave={() => setActive(null)}
                onKeyDown={onKeyDown}
                onBlur={() => setActive(null)}
            >
                {ticks.map((tick) => (
                    <g key={tick} aria-hidden="true">
                        <line className={tick === 0 ? "chart__baseline" : "chart__grid"} x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={y(tick)} y2={y(tick)} />
                        <text className="chart__tick" x={MARGIN.left - 8} y={y(tick)} textAnchor="end" dominantBaseline="middle">{formatAxisNumber(tick, axisMax)}</text>
                    </g>
                ))}
                {hours.map((hour, index) => index % every === 0 && (
                    <text key={hour.start} className="chart__tick" x={x(index)} y={HEIGHT - 8} textAnchor="middle" aria-hidden="true">
                        {String(utcHour(hour.start)).padStart(2, "0")}
                    </text>
                ))}
                {runs(hours).map((run) => {
                    const upper = run.map((index) => `${x(index)},${y(hours[index].activity!.upper)}`);
                    const lower = run.slice().reverse().map((index) => `${x(index)},${y(hours[index].activity!.lower)}`);
                    const line = run.map((index) => `${x(index)},${y(hours[index].activity!.expected)}`).join(" ");
                    return (
                        <g key={run[0]} aria-hidden="true">
                            <polygon className="forecast-range" points={[...upper, ...lower].join(" ")} fill={color} />
                            {run.length > 1
                                ? <polyline className="chart__line" stroke={color} points={line} />
                                : <circle cx={x(run[0])} cy={y(hours[run[0]].activity!.expected)} r={3} fill={color} />}
                        </g>
                    );
                })}
                {threshold !== null && (
                    <g aria-hidden="true">
                        <line className="forecast-reference" x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={y(threshold)} y2={y(threshold)} />
                        <text className="chart__tick" x={MARGIN.left + plotWidth + 4} y={y(threshold)} dominantBaseline="middle">open</text>
                    </g>
                )}
                {activeHour && (
                    <g aria-hidden="true">
                        <line className="chart__crosshair" x1={x(active!)} x2={x(active!)} y1={MARGIN.top} y2={MARGIN.top + plotHeight} />
                        {activeHour.activity && <circle className="chart__marker" cx={x(active!)} cy={y(activeHour.activity.expected)} r={4} fill={color} />}
                    </g>
                )}
            </svg>
            {activeHour && <HourTooltip hour={activeHour} x={x(active!)} y={MARGIN.top} width={width} />}
        </div>
    );
}
