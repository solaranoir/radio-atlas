import { useEffect, useId, useRef, useState } from "react";
import type { StoryRequest } from "../api/qsoStories";
import { EvidenceList } from "./EvidenceList";
import { FlagForm } from "./FlagForm";
import { CONFIDENCE_WORDS, evidenceAnchor, formatUtc, SECTION_TITLES } from "./presentation";
import { useQsoStory } from "./useQsoStory";
import "./stories.css";

interface StoryPanelProps {
    /** Names the event; a new key loads a new story. */
    storyKey: string;
    request: StoryRequest;
    title: string;
    onClose: () => void;
    /** Offered on evidence whose raw reports are retained. */
    onShowTime?: (start: string) => void;
}

/**
 * A QSO Story: the AI-written explanation, kept visually apart from the
 * measured evidence it cites (ADR-004). Citation markers open their evidence;
 * evidence can move replay to its time. Visitors can ask for a new story or
 * flag this one for review.
 */
export function StoryPanel({ storyKey, request, title, onClose, onShowTime }: StoryPanelProps) {
    const panelId = useId().replace(/:/g, "");
    const container = useRef<HTMLDivElement>(null);
    const story = useQsoStory(storyKey, request);
    const [openEvidence, setOpenEvidence] = useState<string | null>(null);
    const [flagging, setFlagging] = useState(false);
    useEffect(() => { container.current?.focus(); }, []);

    const result = story.result;
    const evidence = result?.story?.evidence ?? result?.evidence ?? [];
    const gaps = result?.story?.gaps ?? result?.gaps ?? [];
    const number = new Map(evidence.map((item, index) => [item.id, index + 1]));

    function cite(id: string) {
        setOpenEvidence(id);
        // After the item opens, move focus to it so keyboard users land there too.
        requestAnimationFrame(() => {
            const element = document.getElementById(evidenceAnchor(panelId, id));
            element?.scrollIntoView?.({ block: "nearest" });
            element?.focus();
        });
    }

    return (
        <div
            ref={container}
            className="story-panel"
            role="dialog"
            aria-labelledby={`${panelId}-title`}
            aria-busy={story.loading}
            tabIndex={-1}
            onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}
        >
            <header className="story-panel__header">
                <h3 id={`${panelId}-title`}>Story: {title}</h3>
                <button type="button" className="secondary-button" onClick={onClose}>Close</button>
            </header>

            {story.loading && <p className="story-panel__status" role="status">Writing the story from the evidence… this can take a few seconds.</p>}
            {story.error && (
                <p className="story-panel__error" role="alert">
                    {story.error} <button type="button" className="secondary-button" onClick={story.retry}>Retry</button>
                </p>
            )}

            {result && (result.status === "previous" || result.status === "unavailable") && result.message && (
                <p className="story-panel__notice" role="status">{result.message}</p>
            )}

            {result?.story && (
                <article className="story-ai" aria-label="Written by AI">
                    <p className="story-ai__label">
                        <span className="story-ai__badge">AI</span>
                        Written by {result.story.model} from the evidence below ·
                        <strong className={`story-ai__confidence story-ai__confidence--${result.story.confidence}`}> {CONFIDENCE_WORDS[result.story.confidence]}</strong>
                    </p>
                    <h4 className="story-ai__headline">{result.story.headline}</h4>
                    {result.story.sections.map((section) => (
                        <section key={section.kind} className="story-ai__section">
                            <h5>{SECTION_TITLES[section.kind]}</h5>
                            <p>
                                {section.sentences.map((sentence, index) => (
                                    <span key={index}>
                                        {sentence.text}
                                        {sentence.citations.map((id) => number.has(id) && (
                                            <button
                                                key={id}
                                                type="button"
                                                className="story-ai__cite"
                                                aria-label={`Evidence ${number.get(id)}: ${evidence[number.get(id)! - 1].statement}`}
                                                onClick={() => cite(id)}
                                            >
                                                {number.get(id)}
                                            </button>
                                        ))}
                                        {" "}
                                    </span>
                                ))}
                            </p>
                        </section>
                    ))}
                    {result.story.limitations && <p className="story-ai__limits"><strong>Limits:</strong> {result.story.limitations}</p>}
                    <p className="story-ai__meta">Generated {formatUtc(result.story.generated_at)} · {result.story.template}</p>
                    <div className="story-ai__actions">
                        <button type="button" className="secondary-button" onClick={story.regenerate} disabled={story.loading}>Write a new story</button>
                        {!flagging && <button type="button" className="secondary-button" onClick={() => setFlagging(true)}>Flag a problem</button>}
                    </div>
                    {flagging && <FlagForm storyId={result.story.id} onDone={() => setFlagging(false)} />}
                </article>
            )}

            {result && (
                <EvidenceList
                    panelId={panelId}
                    items={evidence}
                    gaps={gaps}
                    open={openEvidence}
                    onToggle={(id) => setOpenEvidence((current) => current === id ? null : id)}
                    onShowTime={onShowTime}
                />
            )}
        </div>
    );
}
