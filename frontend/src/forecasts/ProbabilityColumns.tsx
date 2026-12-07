import { useState, type KeyboardEvent, type PointerEvent } from "react";
import type { ForecastHour } from "../api/forecasts";
import { useElementWidth } from "../statistics/charts/useElementWidth";
import { ConfidenceStrip } from "./ConfidenceStrip";
import { HourTooltip } from "./HourTooltip";
import { OPEN_AT, utcHour } from "./presentation";

const MARGIN = { top: 10, right: 12, bottom: 34, left: 44 };
const HEIGHT = 200;
const RADIUS = 4;
const TICKS = [0, 0.5, 1];

/** A column rounded at its data end (top), square at the baseline. */
function columnPath(x: number, top: number, width: number, bottom: number): string {
    const r = Math.min(RADIUS, width / 2, bottom - top);
    return `M${x},${bottom}V${top + r}Q${x},${top} ${x + r},${top}H${x + width - r}Q${x + width},${top} ${x + width},${top + r}V${bottom}Z`;
}

/**
 * Chance of opening per hour on a fixed 0–100% axis (never auto-scaled, so
 * 50% always sits in one place), with a dashed 50% line and the confidence
 * strip under the columns.
 */
export function ProbabilityColumns({ label, hours, color }: { label: string; hours: readonly ForecastHour[]; color: string }) {
    const [container, width] = useElementWidth<HTMLDivElement>();
    const [active, setActive] = useState<number | null>(null);
    const plotWidth = Math.max(width - MARGIN.left - MARGIN.right, 1);
    const plotHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
    const slot = plotWidth / Math.max(hours.length, 1);
    const column = Math.max(Math.min(24, slot - 2), 1);
    const left = (index: number) => MARGIN.left + index * slot + (slot - column) / 2;
    const y = (value: number) => MARGIN.top + plotHeight * (1 - value);
    const baseline = y(0);
    const every = hours.length > 24 ? 6 : 3;

    function onPointerMove(event: PointerEvent<SVGSVGElement>) {
        const offset = event.clientX - event.currentTarget.getBoundingClientRect().left - MARGIN.left;
        const index = Math.floor(offset / slot);
        setActive(index >= 0 && index < hours.length ? index : null);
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
                {TICKS.map((tick) => (
                    <g key={tick} aria-hidden="true">
                        <line className={tick === 0 ? "chart__baseline" : "chart__grid"} x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={y(tick)} y2={y(tick)} />
                        <text className="chart__tick" x={MARGIN.left - 8} y={y(tick)} textAnchor="end" dominantBaseline="middle">{Math.round(tick * 100)}%</text>
                    </g>
                ))}
                <line className="forecast-reference" x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={y(OPEN_AT)} y2={y(OPEN_AT)} aria-hidden="true" />
                {hours.map((hour, index) => {
                    const top = y(hour.opening_probability);
                    return (
                        <g key={hour.start} aria-hidden="true">
                            {active === index && <rect className="chart__hit forecast-columns__hover" x={MARGIN.left + index * slot} y={MARGIN.top} width={slot} height={plotHeight} />}
                            {baseline - top >= 1 && <path d={columnPath(left(index), top, column, baseline)} fill={color} />}
                            {index % every === 0 && (
                                <text className="chart__tick" x={left(index) + column / 2} y={HEIGHT - 6} textAnchor="middle">
                                    {String(utcHour(hour.start)).padStart(2, "0")}
                                </text>
                            )}
                        </g>
                    );
                })}
                <ConfidenceStrip levels={hours.map((hour) => hour.confidence.level)} x={left} width={column} y={baseline + 8} />
            </svg>
            {active !== null && hours[active] && (
                <HourTooltip hour={hours[active]} x={left(active) + column / 2} y={MARGIN.top} width={width} />
            )}
        </div>
    );
}
