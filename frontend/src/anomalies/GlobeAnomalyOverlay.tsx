import { lazy, Suspense, useRef, useState, type CSSProperties } from "react";
import type { DetectedAnomaly } from "../api/anomalies";
import { AnomalyPopover } from "./AnomalyPopover";
import { countLabel, dimensionLabel, severityStyle } from "./presentation";

const StoryPanel = lazy(() =>
    import("../stories/StoryPanel").then((module) => ({
        default: module.StoryPanel,
    })),
);

/** Chips shown before the rest are folded into "N more". */
export const OVERLAY_CHIP_LIMIT = 5;

interface GlobeAnomalyOverlayProps {
    /** Active events, most severe first. */
    anomalies: readonly DetectedAnomaly[];
    heading: string;
    error: string | null;
    /** Station events with no known location, so not drawn on the globe. */
    unplaced: number;
}

/**
 * Lists active anomalies over the globe. Band and solar events have no
 * location, so this is where they appear; station events are also drawn at
 * the station. Each chip opens a detail popover.
 */
export function GlobeAnomalyOverlay({ anomalies, heading, error, unplaced }: GlobeAnomalyOverlayProps) {
    const [open, setOpen] = useState<{ ids: string[]; title: string } | null>(null);
    const [story, setStory] = useState<DetectedAnomaly | null>(null);
    const opener = useRef<HTMLButtonElement | null>(null);
    if (!anomalies.length && !error)
        return null;
    const chips = anomalies.slice(0, OVERLAY_CHIP_LIMIT);
    const hidden = anomalies.length - chips.length;
    const show = (button: HTMLButtonElement, ids: string[], title: string) => {
        opener.current = button;
        setOpen({ ids, title });
    };
    const close = () => {
        setOpen(null);
        opener.current?.focus();
    };
    const explain = (anomaly: DetectedAnomaly) => {
        setOpen(null);
        setStory(anomaly);
    };
    const closeStory = () => {
        setStory(null);
        opener.current?.focus();
    };
    const selected = open ? anomalies.filter((anomaly) => open.ids.includes(anomaly.id)) : [];
    return (
        <section className="globe-anomalies" aria-label="Anomalies on the globe">
            <h2>{heading}</h2>
            {error && <p role="alert">{error}</p>}
            {anomalies.length > 0 && <p className="globe-anomalies__summary">{countLabel(anomalies.length)}{unplaced ? ` · ${unplaced} without a known location` : ""}</p>}
            <ul>
                {chips.map((anomaly) => {
                    const severity = severityStyle(anomaly.severity);
                    return (
                        <li key={anomaly.id}>
                            <button type="button" className="anomaly-chip" style={{ "--anomaly-color": severity.color } as CSSProperties}
                                aria-haspopup="dialog" onClick={(event) => show(event.currentTarget, [anomaly.id], `${severity.label} anomaly`)}>
                                <span className="anomaly-badge">{severity.label}</span> {dimensionLabel(anomaly)}
                            </button>
                        </li>
                    );
                })}
                {hidden > 0 && <li><button type="button" className="anomaly-chip" aria-haspopup="dialog" onClick={(event) => show(event.currentTarget, anomalies.map((a) => a.id), countLabel(anomalies.length))}>{hidden} more</button></li>}
            </ul>
            {open && selected.length > 0 && <AnomalyPopover anomalies={selected} heading={open.title} onClose={close} onExplain={explain} />}
            {story && (
                <Suspense fallback={<p className="globe-anomalies__summary" role="status">Loading explanation…</p>}>
                    <StoryPanel storyKey={story.id} request={{ anomaly_id: story.id }} title={dimensionLabel(story)} onClose={closeStory} />
                </Suspense>
            )}
        </section>
    );
}
