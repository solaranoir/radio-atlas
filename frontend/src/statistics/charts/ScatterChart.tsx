import { memo, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { formatAxisNumber, linearScale, niceTicks } from "../scale";
import { ChartTooltip, type TooltipRow } from "./ChartCard";
import { useElementWidth } from "./useElementWidth";

export interface ScatterPoint {
    key: string;
    x: number;
    y: number;
    title: string;
    rows: readonly TooltipRow[];
}

interface ScatterChartProps {
    label: string;
    xLabel: string;
    yLabel: string;
    points: readonly ScatterPoint[];
    color: string;
    height?: number;
}

const MARGIN = { top: 12, right: 16, bottom: 44, left: 56 };
/** Pointer distance (px) within which the nearest point is picked. */
const HIT_RADIUS = 24;

/**
 * One-series scatter. The pointer picks the nearest point within 24px, so
 * dots do not have to be hit dead-center; focus the plot and use the arrow
 * keys to step through points in x order.
 */
export const ScatterChart = memo(function ScatterChart({ label, xLabel, yLabel, points, color, height = 240 }: ScatterChartProps) {
    const [container, width] = useElementWidth<HTMLDivElement>();
    const [active, setActive] = useState<number | null>(null);
    const cachedBounds = useRef<{ left: number; top: number } | null>(null);

    const layout = useMemo(() => {
        const ordered = [...points].sort((a, b) => a.x - b.x || a.y - b.y);
        const xTicks = niceTicks(Math.min(...ordered.map((p) => p.x)), Math.max(...ordered.map((p) => p.x)));
        const yTicks = niceTicks(Math.min(0, ...ordered.map((p) => p.y)), Math.max(...ordered.map((p) => p.y)));
        const plotWidth = Math.max(width - MARGIN.left - MARGIN.right, 1);
        const plotHeight = height - MARGIN.top - MARGIN.bottom;
        const x = linearScale(xTicks[0], xTicks[xTicks.length - 1], MARGIN.left, MARGIN.left + plotWidth);
        const y = linearScale(yTicks[0], yTicks[yTicks.length - 1], MARGIN.top + plotHeight, MARGIN.top);
        const projected = ordered.map((point) => ({
            point,
            cx: x(point.x),
            cy: y(point.y),
        }));
        return { ordered, xTicks, yTicks, plotWidth, plotHeight, x, y, projected };
    }, [points, width, height]);

    const { ordered, xTicks, yTicks, plotWidth, plotHeight, x, y, projected } = layout;

    function onPointerEnter(event: PointerEvent<SVGSVGElement>) {
        const rect = event.currentTarget.getBoundingClientRect();
        cachedBounds.current = { left: rect.left, top: rect.top };
    }

    function onPointerMove(event: PointerEvent<SVGSVGElement>) {
        const bounds = cachedBounds.current ?? (() => {
            const rect = event.currentTarget.getBoundingClientRect();
            const next = { left: rect.left, top: rect.top };
            cachedBounds.current = next;
            return next;
        })();
        const px = event.clientX - bounds.left;
        const py = event.clientY - bounds.top;
        let best: number | null = null;
        let bestDistance = HIT_RADIUS;
        for (let index = 0; index < projected.length; index += 1) {
            const distance = Math.hypot(projected[index].cx - px, projected[index].cy - py);
            if (distance <= bestDistance) {
                best = index;
                bestDistance = distance;
            }
        }
        setActive((previous) => (previous === best ? previous : best));
    }

    function onPointerLeave() {
        cachedBounds.current = null;
        setActive(null);
    }

    function onKeyDown(event: KeyboardEvent<SVGSVGElement>) {
        const last = ordered.length - 1;
        const current = active ?? -1;
        const next = { ArrowRight: Math.min(current + 1, last), ArrowLeft: Math.max(current - 1, 0), Home: 0, End: last }[event.key];
        if (next === undefined)
            return;
        event.preventDefault();
        setActive(next);
    }

    const activeProjected = active !== null ? projected[active] : null;

    return (
        <div className="chart" ref={container}>
            <svg
                width={width}
                height={height}
                className="chart__svg"
                role="img"
                aria-label={`${label}. Focus and use the arrow keys to read points, or show the table.`}
                tabIndex={0}
                onPointerEnter={onPointerEnter}
                onPointerMove={onPointerMove}
                onPointerLeave={onPointerLeave}
                onKeyDown={onKeyDown}
                onBlur={() => setActive(null)}
            >
                {yTicks.map((tick) => (
                    <g key={`y${tick}`}>
                        <line className={tick === 0 ? "chart__baseline" : "chart__grid"} x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={y(tick)} y2={y(tick)} />
                        <text className="chart__tick" x={MARGIN.left - 8} y={y(tick)} textAnchor="end" dominantBaseline="middle">
                            {formatAxisNumber(tick, yTicks[yTicks.length - 1])}
                        </text>
                    </g>
                ))}
                {xTicks.map((tick) => (
                    <text key={`x${tick}`} className="chart__tick" x={x(tick)} y={MARGIN.top + plotHeight + 16} textAnchor="middle">
                        {formatAxisNumber(tick, xTicks[xTicks.length - 1])}
                    </text>
                ))}
                <text className="chart__axis-title" x={MARGIN.left + plotWidth / 2} y={height - 4} textAnchor="middle">{xLabel}</text>
                <text className="chart__axis-title" transform={`translate(12 ${MARGIN.top + plotHeight / 2}) rotate(-90)`} textAnchor="middle">{yLabel}</text>
                {projected.map(({ point: item, cx, cy }, index) => (
                    <circle
                        key={item.key}
                        className={index === active ? "chart__dot is-active" : "chart__dot"}
                        cx={cx}
                        cy={cy}
                        r={index === active ? 6 : 4}
                        fill={color}
                    />
                ))}
            </svg>
            {activeProjected && (
                <ChartTooltip
                    title={activeProjected.point.title}
                    x={activeProjected.cx}
                    y={Math.max(activeProjected.cy - 12, 0)}
                    width={width}
                    rows={activeProjected.point.rows}
                />
            )}
        </div>
    );
});
