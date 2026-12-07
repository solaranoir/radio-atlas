import { useEffect, useId, useRef, type CSSProperties } from "react";
import type { DetectedAnomaly } from "../api/anomalies";
import { formatTimelineTime } from "../timeline/presentation";
import { dimensionLabel, directionLabel, severityStyle, typeLabel } from "./presentation";
import "./anomalies.css";

/** Most events listed at once; the rest are counted. */
export const POPOVER_LIMIT = 8;

interface AnomalyPopoverProps {
    anomalies: readonly DetectedAnomaly[];
    heading: string;
    onClose: () => void;
    /** Offered when the popover can move replay to the events' time. */
    onReplay?: () => void;
    /** Offered when an event's QSO Story can be shown. */
    onExplain?: (anomaly: DetectedAnomaly) => void;
    /** Horizontal anchor as a fraction 0–1 of the containing block. */
    anchor?: number;
    className?: string;
}

/**
 * Detail card for one or more anomalies. Non-modal: focus moves into it on
 * open, Escape or Close dismisses it, and the opener restores focus.
 */
export function AnomalyPopover({ anomalies, heading, onClose, onReplay, onExplain, anchor, className }: AnomalyPopoverProps) {
    const container = useRef<HTMLDivElement | null>(null);
    const headingId = useId();
    useEffect(() => { container.current?.focus(); }, []);
    const shown = anomalies.slice(0, POPOVER_LIMIT);
    const style: CSSProperties | undefined = anchor === undefined ? undefined : {
        // Keeps the card inside its container whatever the anchor.
        left: `${anchor * 100}%`, transform: `translateX(-${anchor * 100}%)`,
    };
    return (
        <div ref={container} className={`anomaly-popover ${className ?? ""}`} role="dialog" aria-labelledby={headingId} tabIndex={-1} style={style}
            onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
            <header className="anomaly-popover__header">
                <h3 id={headingId}>{heading}</h3>
                <button className="secondary-button" type="button" onClick={onClose}>Close</button>
            </header>
            <ul className="anomaly-popover__list">
                {shown.map((anomaly) => {
                    const severity = severityStyle(anomaly.severity);
                    return (
                        <li key={anomaly.id} className="anomaly-popover__item" style={{ "--anomaly-color": severity.color } as CSSProperties}>
                            <p className="anomaly-popover__kicker"><span className="anomaly-badge">{severity.label}</span> {typeLabel(anomaly.anomaly_type)}</p>
                            <p className="anomaly-popover__title"><strong>{dimensionLabel(anomaly)}</strong> · {directionLabel(anomaly.direction)}</p>
                            {anomaly.evidence.explanation && <p>{anomaly.evidence.explanation}</p>}
                            <dl>
                                <div><dt>Time (UTC)</dt><dd>{formatTimelineTime(anomaly.bucket_start, true)} – {formatTimelineTime(anomaly.bucket_end, true)}</dd></div>
                                {anomaly.robust_z !== null && <div><dt>Robust z</dt><dd>{anomaly.robust_z.toFixed(1)}</dd></div>}
                                <div><dt>Score</dt><dd>{anomaly.score.toFixed(2)}</dd></div>
                            </dl>
                            {!anomaly.source_observations.retained && <p className="anomaly-popover__note">Raw reports for this time have aged out; the evidence above is the record.</p>}
                            {onExplain && <button className="secondary-button" type="button" aria-haspopup="dialog" aria-label={`Explain this: ${dimensionLabel(anomaly)}`} onClick={() => onExplain(anomaly)}>Explain this</button>}
                        </li>
                    );
                })}
            </ul>
            {anomalies.length > shown.length && <p className="anomaly-popover__note">{(anomalies.length - shown.length).toLocaleString()} more not shown.</p>}
            {onReplay && <button className="secondary-button" type="button" onClick={onReplay}>Replay from this time</button>}
        </div>
    );
}
