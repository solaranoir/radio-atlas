import { memo, useMemo, useState } from "react";
import { formatAxisNumber, linearScale, niceTicks } from "../scale";
import { ChartTooltip } from "./ChartCard";
import { useElementWidth } from "./useElementWidth";

export interface BarSegment {
    key: string;
    label: string;
    value: number;
    color: string;
}

export interface BarRow {
    key: string;
    label: string;
    segments: readonly BarSegment[];
    /** Extra tooltip lines after the segments (for example average SNR). */
    details?: readonly { key: string; label: string; value: string }[];
}

interface BarChartProps {
    label: string;
    rows: readonly BarRow[];
    formatValue: (value: number) => string;
    labelWidth?: number;
}

const ROW = 30;
const BAR = 18;
const GAP = 2;
const RADIUS = 4;
const MARGIN = { top: 4, right: 56, bottom: 24 };

/** A bar whose data end is rounded and whose baseline end is square. */
function barPath(x: number, y: number, width: number, height: number, roundEnd: boolean): string {
    const r = roundEnd ? Math.min(RADIUS, width, height / 2) : 0;
    return [
        `M${x},${y}`,
        `H${x + width - r}`,
        r ? `Q${x + width},${y} ${x + width},${y + r}` : "",
        `V${y + height - r}`,
        r ? `Q${x + width},${y + height} ${x + width - r},${y + height}` : "",
        `H${x}`,
        "Z",
    ].join("");
}

/**
 * Horizontal bars, optionally stacked, from one zero baseline. Each row is a
 * focusable hit target (the full row height) with its own tooltip; the total
 * is labelled at the bar's tip.
 */
export const BarChart = memo(function BarChart({ label, rows, formatValue, labelWidth = 88 }: BarChartProps) {
    const [container, width] = useElementWidth<HTMLDivElement>();
    const [active, setActive] = useState<string | null>(null);

    const layout = useMemo(() => {
        const totals = rows.map((row) => row.segments.reduce((sum, segment) => sum + segment.value, 0));
        const ticks = niceTicks(0, Math.max(...totals, 0));
        const left = labelWidth;
        const plotWidth = Math.max(width - left - MARGIN.right, 1);
        const height = MARGIN.top + rows.length * ROW + MARGIN.bottom;
        const x = linearScale(0, ticks[ticks.length - 1], left, left + plotWidth);
        const renderedRows = rows.map((row, index) => {
            const top = MARGIN.top + index * ROW;
            const barTop = top + (ROW - BAR) / 2;
            const visible = row.segments.filter((segment) => segment.value > 0);
            let cursor = left;
            const paths = visible.map((segment, segmentIndex) => {
                const isLast = segmentIndex === visible.length - 1;
                const segmentWidth = x(segment.value) - left;
                const drawn = Math.max(segmentWidth - (isLast ? 0 : GAP), 1);
                const d = barPath(cursor, barTop, drawn, BAR, isLast);
                cursor += segmentWidth;
                return { key: segment.key, d, color: segment.color };
            });
            const summary = row.segments.map((segment) => `${segment.label} ${formatValue(segment.value)}`).join(", ");
            return {
                row,
                top,
                total: totals[index],
                ariaLabel: `${row.label}: ${formatValue(totals[index])}${row.segments.length > 1 ? ` (${summary})` : ""}`,
                paths,
            };
        });
        return { totals, ticks, left, plotWidth, height, x, renderedRows };
    }, [rows, width, labelWidth, formatValue]);

    const { totals, ticks, left, plotWidth, height, x, renderedRows } = layout;
    const activeIndex = active === null ? -1 : rows.findIndex((row) => row.key === active);
    const activeRow = activeIndex >= 0 ? rows[activeIndex] : null;

    return (
        <div className="chart" ref={container}>
            <svg width={width} height={height} className="chart__svg" role="group" aria-label={label}>
                {ticks.map((tick) => (
                    <g key={tick} aria-hidden="true">
                        <line className={tick === 0 ? "chart__baseline" : "chart__grid"} x1={x(tick)} x2={x(tick)} y1={MARGIN.top} y2={height - MARGIN.bottom} />
                        <text className="chart__tick" x={x(tick)} y={height - 6} textAnchor="middle">
                            {formatAxisNumber(tick, ticks[ticks.length - 1])}
                        </text>
                    </g>
                ))}
                {renderedRows.map(({ row, top, total, ariaLabel, paths }) => (
                    <g
                        key={row.key}
                        className={row.key === active ? "chart__bar-row is-active" : "chart__bar-row"}
                        tabIndex={0}
                        role="img"
                        aria-label={ariaLabel}
                        onPointerEnter={() => setActive(row.key)}
                        onPointerLeave={() => setActive(null)}
                        onFocus={() => setActive(row.key)}
                        onBlur={() => setActive(null)}
                    >
                        <rect className="chart__hit" x={0} y={top} width={width} height={ROW} />
                        <text className="chart__category" x={left - 8} y={top + ROW / 2} textAnchor="end" dominantBaseline="middle">
                            {row.label}
                        </text>
                        {paths.map((segment) => (
                            <path key={segment.key} d={segment.d} fill={segment.color} />
                        ))}
                        <text className="chart__value" x={x(total) + 6} y={top + ROW / 2} dominantBaseline="middle">
                            {formatValue(total)}
                        </text>
                    </g>
                ))}
            </svg>
            {activeRow && (
                <ChartTooltip
                    title={activeRow.label}
                    x={Math.min(x(totals[activeIndex]), left + plotWidth / 2)}
                    y={MARGIN.top + (activeIndex + 1) * ROW}
                    width={width}
                    rows={[
                        ...activeRow.segments.map((segment) => ({ key: segment.key, label: segment.label, value: formatValue(segment.value), color: segment.color })),
                        ...(activeRow.details ?? []),
                    ]}
                />
            )}
        </div>
    );
});
