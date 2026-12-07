import type { EvidenceGap, EvidenceItem } from "../api/qsoStories";
import { CONFIDENCE_WORDS, describeSource, evidenceAnchor, formatMetric, formatUtc } from "./presentation";

/**
 * The measured evidence behind a story, numbered as the citations are.
 * Visually distinct from the AI-written text (ADR-004).
 */
export function EvidenceList({ panelId, items, gaps, open, onToggle, onShowTime }: {
    panelId: string;
    items: readonly EvidenceItem[];
    gaps: readonly EvidenceGap[];
    /** The item opened from a citation, or by the visitor. */
    open: string | null;
    onToggle: (id: string) => void;
    onShowTime?: (start: string) => void;
}) {
    return (
        <section className="story-evidence" aria-labelledby={`${panelId}-evidence`}>
            <h4 id={`${panelId}-evidence`}>Observed evidence</h4>
            <p className="story-evidence__note">Measured by Radio Atlas, not written by AI.</p>
            {items.length === 0 && <p className="story-evidence__note">No evidence was found for this event.</p>}
            <ol className="story-evidence__list">
                {items.map((item, index) => {
                    const isOpen = open === item.id;
                    const detail = item.detail;
                    return (
                        <li key={item.id} id={evidenceAnchor(panelId, item.id)} tabIndex={-1} className={isOpen ? "story-evidence__item is-open" : "story-evidence__item"}>
                            <button type="button" className="story-evidence__toggle" aria-expanded={isOpen} onClick={() => onToggle(item.id)}>
                                <span className="story-evidence__number">{index + 1}</span>
                                <span>{item.statement}</span>
                            </button>
                            {isOpen && (
                                <div className="story-evidence__detail">
                                    <p>{CONFIDENCE_WORDS[item.confidence]}</p>
                                    {detail && (
                                        <>
                                            <ul>{detail.metrics.map((metric) => <li key={metric.name}>{formatMetric(metric)}</li>)}</ul>
                                            <p>{formatUtc(detail.window_start)} to {formatUtc(detail.window_end)} · {describeSource(detail.source)}</p>
                                            {detail.observations.retained
                                                ? onShowTime && (
                                                    <button type="button" className="secondary-button" onClick={() => onShowTime(detail.window_start)}>
                                                        Replay from {formatUtc(detail.window_start)}
                                                    </button>
                                                )
                                                : <p className="story-evidence__note">The raw reports for this time have aged out; this summary is the record.</p>}
                                        </>
                                    )}
                                </div>
                            )}
                        </li>
                    );
                })}
            </ol>
            {gaps.length > 0 && (
                <>
                    <h5>Not available</h5>
                    <ul className="story-evidence__gaps">{gaps.map((gap) => <li key={`${gap.kind}-${gap.reason}`}>{gap.reason}</li>)}</ul>
                </>
            )}
        </section>
    );
}
