import type { ConfidenceLevel } from "../api/forecasts";

/**
 * Confidence as line style under each hour: solid (high), dashed (medium),
 * none (low). A second channel beside the fill, never a colour.
 */
export function ConfidenceStrip({ levels, x, width, y }: {
    levels: readonly ConfidenceLevel[];
    /** Left edge of hour ``index``. */
    x: (index: number) => number;
    width: number;
    y: number;
}) {
    return (
        <g aria-hidden="true">
            {levels.map((level, index) => level === "low"
                ? null
                : <line key={index} className={`confidence-strip confidence-strip--${level}`} x1={x(index)} x2={x(index) + width} y1={y} y2={y} />)}
        </g>
    );
}

export function ConfidenceLegend() {
    return (
        <ul className="forecast-legend__confidence" aria-label="Confidence">
            <li><svg width="22" height="6" aria-hidden="true"><line className="confidence-strip confidence-strip--high" x1="1" x2="21" y1="3" y2="3" /></svg>High</li>
            <li><svg width="22" height="6" aria-hidden="true"><line className="confidence-strip confidence-strip--medium" x1="1" x2="21" y1="3" y2="3" /></svg>Medium</li>
            <li><svg width="22" height="6" aria-hidden="true" />Low (no line)</li>
        </ul>
    );
}
