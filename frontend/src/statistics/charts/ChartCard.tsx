import { useState, type ReactNode } from "react";

export interface LegendItem {
    key: string;
    label: string;
    color: string;
    shape: "line" | "rect" | "dot";
}

export function Legend({ items }: { items: readonly LegendItem[] }) {
    return (
        <ul className="chart-legend" aria-label="Legend">
            {items.map((item) => (
                <li key={item.key} className="chart-legend__item">
                    <span className={`chart-legend__key chart-legend__key--${item.shape}`} style={{ background: item.color }} aria-hidden="true" />
                    {item.label}
                </li>
            ))}
        </ul>
    );
}

export interface TableColumn<Row> {
    key: string;
    label: string;
    numeric?: boolean;
    render: (row: Row) => ReactNode;
}

export function DataTable<Row>({ caption, columns, rows, rowKey }: {
    caption: string;
    columns: readonly TableColumn<Row>[];
    rows: readonly Row[];
    rowKey: (row: Row) => string;
}) {
    return (
        // Focusable so keyboard users can scroll a table wider than its card.
        <div className="chart-table" role="region" aria-label={caption} tabIndex={0}>
            <table>
                <caption className="visually-hidden">{caption}</caption>
                <thead>
                    <tr>
                        {columns.map((column) => (
                            <th key={column.key} scope="col" className={column.numeric ? "is-numeric" : undefined}>{column.label}</th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {rows.map((row) => (
                        <tr key={rowKey(row)}>
                            {columns.map((column) => (
                                <td key={column.key} className={column.numeric ? "is-numeric" : undefined}>{column.render(row)}</td>
                            ))}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}

interface ChartCardProps {
    id: string;
    title: string;
    subtitle?: ReactNode;
    legend?: readonly LegendItem[];
    loading: boolean;
    error: string | null;
    /** Shown instead of the chart when the loaded data has nothing to draw. */
    empty: string | null;
    table: ReactNode;
    children: ReactNode;
    /** Span the full dashboard width. */
    wide?: boolean;
    /** 3 when the card sits under another h2, such as a forecast's detail. */
    headingLevel?: 2 | 3;
}

/**
 * A titled chart with its legend, a chart/table switch, and load states.
 *
 * While reloading, the previous chart stays at reduced opacity (no skeleton,
 * no layout jump). A failed reload keeps the old chart under the error.
 */
export function ChartCard({ id, title, subtitle, legend, loading, error, empty, table, children, wide = false, headingLevel = 2 }: ChartCardProps) {
    const Heading = headingLevel === 3 ? "h3" : "h2";
    const [showTable, setShowTable] = useState(false);
    const headingId = `${id}-title`;
    const hasContent = empty === null;
    return (
        <section className={wide ? "chart-card chart-card--wide" : "chart-card"} aria-labelledby={headingId} aria-busy={loading}>
            <header className="chart-card__header">
                <div>
                    <Heading id={headingId} className="chart-card__title">{title}</Heading>
                    {subtitle && <p className="chart-card__subtitle">{subtitle}</p>}
                </div>
                {hasContent && (
                    <button type="button" className="chart-card__toggle" aria-pressed={showTable} onClick={() => setShowTable((value) => !value)}>
                        {showTable ? "Show chart" : "Show table"}
                    </button>
                )}
            </header>
            {error && <p className="chart-card__message chart-card__message--error" role="alert">{error}</p>}
            {loading && !hasContent && !error && <p className="chart-card__message" role="status">Loading…</p>}
            {!loading && !hasContent && !error && <p className="chart-card__message">{empty}</p>}
            {hasContent && (
                <div className={loading ? "chart-card__body is-reloading" : "chart-card__body"}>
                    {legend && legend.length > 1 && !showTable && <Legend items={legend} />}
                    {showTable ? table : children}
                </div>
            )}
        </section>
    );
}

export interface TooltipRow {
    key: string;
    label: string;
    value: string;
    color?: string;
}

/** Values lead, labels follow; rows keyed by a short line in the series color. */
export function ChartTooltip({ title, rows, x, y, width }: { title: string; rows: readonly TooltipRow[]; x: number; y: number; width: number }) {
    const flip = x > width * 0.6;
    return (
        <div
            className="chart-tooltip"
            role="status"
            style={{ left: x, top: y, transform: flip ? "translate(calc(-100% - 12px), 0)" : "translate(12px, 0)" }}
        >
            <div className="chart-tooltip__title">{title}</div>
            {rows.map((row) => (
                <div key={row.key} className="chart-tooltip__row">
                    {row.color && <span className="chart-tooltip__key" style={{ background: row.color }} aria-hidden="true" />}
                    <strong>{row.value}</strong>
                    <span>{row.label}</span>
                </div>
            ))}
        </div>
    );
}
