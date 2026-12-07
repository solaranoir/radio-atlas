import { useRef, useState, type KeyboardEvent } from "react";
import type { ForecastHour } from "../api/forecasts";
import { HourTooltip } from "./HourTooltip";
import { bestHours, CONFIDENCE_LABEL, formatPercent, formatUtcHour, probabilityColor, utcHour } from "./presentation";

export interface GridRow {
    key: string;
    label: string;
    /** The forecast hours, or null when the target has no forecast. */
    hours: readonly ForecastHour[] | null;
    /** Why there's no forecast (the API's message). */
    message?: string;
    /** The band's identity colour, shown as a key beside the label. */
    color?: string;
}

interface Position {
    row: number;
    col: number;
}

/**
 * Bands by hour: each cell's fill is the chance of opening (one blue ramp),
 * with a confidence strip under it. Arrow keys move through hours and bands;
 * Enter selects the band for the detail panel.
 */
export function ProbabilityGrid({ rows, selected, onSelect }: {
    rows: readonly GridRow[];
    selected: string | null;
    onSelect: (key: string) => void;
}) {
    const container = useRef<HTMLDivElement>(null);
    const [focus, setFocus] = useState<Position>({ row: 0, col: 0 });
    const [active, setActive] = useState<(Position & { x: number; y: number; width: number }) | null>(null);
    const hourCount = Math.max(0, ...rows.map((row) => row.hours?.length ?? 0));
    const labelled = rows.find((row) => row.hours?.length)?.hours ?? [];
    const every = hourCount > 24 ? 6 : 3;
    const forecastRows = rows.map((row, index) => ({ row, index })).filter(({ row }) => row.hours);

    function show(position: Position, element: HTMLElement) {
        const box = container.current?.getBoundingClientRect();
        const cell = element.getBoundingClientRect();
        setActive({ ...position, x: cell.left - (box?.left ?? 0) + cell.width / 2, y: cell.bottom - (box?.top ?? 0) + 4, width: box?.width ?? 640 });
    }

    function onKeyDown(event: KeyboardEvent<HTMLDivElement>, position: Position) {
        const rowIndexes = forecastRows.map(({ index }) => index);
        const at = rowIndexes.indexOf(position.row);
        const last = (rows[position.row].hours?.length ?? 1) - 1;
        const moves: Record<string, Position> = {
            ArrowRight: { row: position.row, col: Math.min(position.col + 1, last) },
            ArrowLeft: { row: position.row, col: Math.max(position.col - 1, 0) },
            ArrowDown: { row: rowIndexes[Math.min(at + 1, rowIndexes.length - 1)], col: position.col },
            ArrowUp: { row: rowIndexes[Math.max(at - 1, 0)], col: position.col },
            Home: { row: position.row, col: 0 },
            End: { row: position.row, col: last },
        };
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onSelect(rows[position.row].key);
            return;
        }
        const next = moves[event.key];
        if (!next)
            return;
        event.preventDefault();
        setFocus(next);
        const cell = container.current?.querySelector<HTMLElement>(`[data-cell="${next.row}-${next.col}"]`);
        cell?.focus();
    }

    const activeHour = active ? rows[active.row].hours?.[active.col] : undefined;

    return (
        <div className="forecast-grid-wrap" ref={container}>
            <div
                className="forecast-grid"
                role="grid"
                aria-label="Chance of opening by band and hour. Use the arrow keys to move, Enter to show a band's detail."
                style={{ gridTemplateColumns: `5.5rem repeat(${Math.max(hourCount, 1)}, minmax(16px, 1fr)) 9rem` }}
            >
                <div role="row" className="forecast-grid__row forecast-grid__row--head">
                    <span role="columnheader" className="forecast-grid__corner">UTC</span>
                    {labelled.map((hour, index) => (
                        <span key={hour.start} role="columnheader" className="forecast-grid__hour" aria-label={formatUtcHour(hour.start)}>
                            {index % every === 0 ? String(utcHour(hour.start)).padStart(2, "0") : ""}
                        </span>
                    ))}
                    <span role="columnheader" className="forecast-grid__best-head">Best hours</span>
                </div>
                {rows.map((row, rowIndex) => (
                    <div
                        key={row.key}
                        role="row"
                        aria-selected={row.hours ? row.key === selected : undefined}
                        className={row.key === selected ? "forecast-grid__row is-selected" : "forecast-grid__row"}
                    >
                        <span role="rowheader" className="forecast-grid__label">
                            {row.color && <span className="forecast-key" style={{ background: row.color }} aria-hidden="true" />}
                            {row.hours
                                ? <button type="button" className="forecast-grid__select" onClick={() => onSelect(row.key)} aria-pressed={row.key === selected}>{row.label}</button>
                                : row.label}
                        </span>
                        {row.hours
                            ? row.hours.map((hour, col) => {
                                const isFocus = focus.row === rowIndex && focus.col === col;
                                return (
                                    <div
                                        key={hour.start}
                                        role="gridcell"
                                        data-cell={`${rowIndex}-${col}`}
                                        tabIndex={isFocus ? 0 : -1}
                                        className="forecast-grid__cell"
                                        aria-label={`${row.label}, ${formatUtcHour(hour.start)}: ${formatPercent(hour.opening_probability)} chance of opening, ${CONFIDENCE_LABEL[hour.confidence.level].toLowerCase()}`}
                                        onPointerEnter={(event) => show({ row: rowIndex, col }, event.currentTarget)}
                                        onPointerLeave={() => setActive(null)}
                                        onFocus={(event) => {
                                            setFocus({ row: rowIndex, col });
                                            show({ row: rowIndex, col }, event.currentTarget);
                                        }}
                                        onBlur={() => setActive(null)}
                                        onKeyDown={(event) => onKeyDown(event, { row: rowIndex, col })}
                                        onClick={() => onSelect(row.key)}
                                    >
                                        <span className="forecast-grid__fill" style={{ background: probabilityColor(hour.opening_probability) }} />
                                        <span className={`forecast-grid__strip forecast-grid__strip--${hour.confidence.level}`} />
                                    </div>
                                );
                            })
                            : <span role="gridcell" className="forecast-grid__message" style={{ gridColumn: `span ${Math.max(hourCount, 1) + 1}` }}>No forecast: {row.message}</span>}
                        {row.hours && <span role="gridcell" className="forecast-grid__best">{bestHours(row.hours)}</span>}
                    </div>
                ))}
            </div>
            {active && activeHour && (
                <HourTooltip hour={activeHour} label={rows[active.row].label} x={active.x} y={active.y} width={active.width} />
            )}
        </div>
    );
}
