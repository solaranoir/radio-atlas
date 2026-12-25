import { lazy, Suspense, useCallback, useEffect, useId, useMemo, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { formatTimelineTime, formatWindowDuration, replayAnnouncement } from "./presentation";
import { positionAt, positionFraction, SLIDER_STEPS, timestampMicroseconds, zoomRange } from "./time";
import { useTimeline } from "./useTimeline";
import { trailingWindow } from "../replay/replayBuffer";
import { useReplayStore } from "../replay/replayStore";
import { AnomalyPopover } from "../anomalies/AnomalyPopover";
import type { DetectedAnomaly } from "../api/anomalies";
import { activeAt, clusterByPosition, countLabel, dimensionLabel, MARKER_SLOT_PX, severityStyle } from "../anomalies/presentation";
import { useAnomalyEvents } from "../anomalies/useAnomalyEvents";
import "./timeline.css";

const StoryPanel = lazy(() =>
    import("../stories/StoryPanel").then((module) => ({
        default: module.StoryPanel,
    })),
);
export function TimelineScrubber() {
    const timeline = useTimeline();
    const replayLoading = useReplayStore((state) => state.loading);
    const replayError = useReplayStore((state) => state.error);
    const replayCount = useReplayStore((state) => state.observations.length);
    const replaySampled = useReplayStore((state) => state.sampled);
    const [expanded, setExpanded] = useState(false);
    const [story, setStory] = useState<{ anomaly: DetectedAnomaly; fraction: number } | null>(null);
    const dialog = useRef<HTMLDialogElement | null>(null);
    const expandButton = useRef<HTMLButtonElement | null>(null);
    const labelId = useId();
    const descriptionId = useId();
    const range = timeline.visible;
    const position = timeline.position;
    const data = timeline.data;
    const history = timeline.history;
    const restoreFocus = useCallback(() => expandButton.current?.focus(), []);
    const anomalyEvents = useAnomalyEvents(range);
    // Marker slots follow the lane's width; 32 until it has been measured.
    const [slots, setSlots] = useState(32);
    const laneObserver = useRef<ResizeObserver | null>(null);
    const measureLane = useCallback((lane: HTMLDivElement | null) => {
        laneObserver.current?.disconnect();
        laneObserver.current = null;
        if (!lane || typeof ResizeObserver === "undefined")
            return;
        laneObserver.current = new ResizeObserver(([entry]) => {
            if (entry.contentRect.width > 0)
                setSlots(Math.max(1, Math.floor(entry.contentRect.width / MARKER_SLOT_PX)));
        });
        laneObserver.current.observe(lane);
    }, []);
    const rangeStart = range?.start_time;
    const rangeEnd = range?.end_time;
    const anomalyGroups = useMemo(() => rangeStart && rangeEnd ? clusterByPosition(anomalyEvents.anomalies, { start_time: rangeStart, end_time: rangeEnd }, slots) : [],
        [anomalyEvents.anomalies, rangeStart, rangeEnd, slots]);
    const [openGroup, setOpenGroup] = useState<string | null>(null);
    const groupOpener = useRef<HTMLButtonElement | null>(null);
    const closeGroup = () => {
        setOpenGroup(null);
        groupOpener.current?.focus();
    };
    useEffect(() => {
        if (!expanded || !dialog.current)
            return;
        const element = dialog.current;
        const previousOverflow = document.body.style.overflow;
        element.showModal();
        document.body.style.overflow = "hidden";
        return () => {
            element.close();
            document.body.style.overflow = previousOverflow;
            restoreFocus();
        };
    }, [expanded, restoreFocus]);
    const zoom = (direction: "in" | "out") => {
        if (!range || !history || !position)
            return;
        const center = timeline.replay ? position : positionAt(range, 5000);
        timeline.changeRange(zoomRange(range, history, center, direction));
    };
    const chooseMarker = (target: string) => {
        if (!history)
            return;
        const value = timestampMicroseconds(target);
        timeline.seek(value < timestampMicroseconds(history.start_time) ? history.start_time
            : value > timestampMicroseconds(history.end_time) ? history.end_time : target);
    };
    const isFullHistory = range && history && timestampMicroseconds(range.start_time) === timestampMicroseconds(history.start_time) && timestampMicroseconds(range.end_time) === timestampMicroseconds(history.end_time);
    const selectedBucket = data?.buckets.find((bucket) => position && timestampMicroseconds(position) >= timestampMicroseconds(bucket.start_time) && timestampMicroseconds(position) < timestampMicroseconds(bucket.end_time));
    const peakCount = useMemo(() => {
        if (!data)
            return 0;
        let peak = 0;
        for (const bucket of data.buckets) {
            if (bucket.observation_count > peak)
                peak = bucket.observation_count;
        }
        return peak;
    }, [data]);
    const densityMarks = useMemo(() => {
        if (!data || !rangeStart || !rangeEnd)
            return null;
        const activeRange = { start_time: rangeStart, end_time: rangeEnd };
        return (
            <>
                {data.buckets.map((bucket) => {
                    const start = positionFraction(activeRange, bucket.start_time) * 1000;
                    const width = positionFraction(activeRange, bucket.end_time) * 1000 - start;
                    return <rect key={bucket.start_time} x={start} width={width} y={100 - bucket.normalized_density * 100} height={bucket.normalized_density * 100}/>;
                })}
                {data.events.map((event) => {
                    const x = positionFraction(activeRange, event.start_time) * 1000;
                    return <line key={`${event.source}:${event.id}`} className="timeline__marker" x1={x} x2={x} y1="0" y2="100"/>;
                })}
            </>
        );
    }, [data, rangeStart, rangeEnd]);
    const panel = (<section className="timeline" aria-labelledby={labelId}>
            <header className="timeline__heading">
                <div><h2 id={labelId}>Explore radio activity</h2><p>Find a time to replay</p></div>
                <button ref={expanded ? undefined : expandButton} className="secondary-button timeline__fullscreen" type="button" aria-label={expanded ? "Close full-screen timeline" : "Expand timeline"} title={expanded ? "Exit full screen" : "View full screen"} onClick={() => setExpanded(!expanded)}>
                    <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <path d={expanded ? "M4 9h5V4M15 4v5h5M20 15h-5v5M9 20v-5H4" : "M9 4H4v5M15 4h5v5M20 15v5h-5M4 15v5h5"}/>
                    </svg>
                </button>
            </header>
            {timeline.loading && <p role="status">Loading historical activity…</p>}
            {timeline.error && <p role="alert">{timeline.error}</p>}
            {data && !range && <p>No historical observations are available yet.</p>}
            {range && position && data && (<>
                    <div className="timeline__window">
                        <div><span className="timeline__eyebrow">Visible time range · UTC</span><p><strong>{formatTimelineTime(range.start_time)} — {formatTimelineTime(range.end_time)}</strong></p><p>{formatWindowDuration(range)} shown</p></div>
                        <div className="timeline__actions">
                            <button className="secondary-button" type="button" title="Halve the time range to see more detail" disabled={!history || timestampMicroseconds(range.end_time) - timestampMicroseconds(range.start_time) <= 1n} onClick={() => zoom("in")}>Show less time</button>
                            <button className="secondary-button" type="button" title="Double the time range to see more history" disabled={!history || Boolean(isFullHistory)} onClick={() => zoom("out")}>Show more time</button>
                            <button className="secondary-button" type="button" disabled={!history || Boolean(isFullHistory)} onClick={() => timeline.changeRange(null)}>All history</button>
                            <button className="secondary-button" type="button" onClick={timeline.refresh}>Refresh timeline</button>
                        </div>
                    </div>
                    <figure className="timeline__figure">
                        <figcaption><strong>Reception reports over time</strong><span>Highest interval: {peakCount.toLocaleString()} reports</span></figcaption>
                        <div ref={measureLane} className="timeline__anomaly-lane" role="group" aria-label="Anomalies by time">
                            {anomalyGroups.map((group) => {
                const top = severityStyle(group.anomalies[0].severity);
                const current = Boolean(timeline.replay) && activeAt(group.anomalies, position).length > 0;
                const style = { left: `${group.fraction * 100}%`, "--anomaly-color": top.color, "--marker-size": `${0.6 + top.rank * 0.2}rem` } as CSSProperties;
                return <button key={group.key} type="button" className="timeline__anomaly-marker" style={style} aria-haspopup="dialog" aria-expanded={openGroup === group.key} aria-current={current ? "true" : undefined}
                    aria-label={`${countLabel(group.anomalies.length)}, ${formatTimelineTime(group.start)} to ${formatTimelineTime(group.end)} UTC. Most severe: ${top.label}, ${dimensionLabel(group.anomalies[0])}`}
                    onClick={(event) => { groupOpener.current = event.currentTarget; setOpenGroup(openGroup === group.key ? null : group.key); }}/>;
            })}
                            {(() => {
                const group = anomalyGroups.find((candidate) => candidate.key === openGroup);
                return group && <AnomalyPopover anomalies={group.anomalies} anchor={group.fraction} heading={`${countLabel(group.anomalies.length)} · ${formatTimelineTime(group.start, true)} – ${formatTimelineTime(group.end, true)} UTC`} onClose={closeGroup}
                    onReplay={() => { chooseMarker(group.start); closeGroup(); }}
                    onExplain={(anomaly) => { setStory({ anomaly, fraction: group.fraction }); setOpenGroup(null); }}/>;
            })()}
                            {story && (
                                <Suspense fallback={<p className="timeline__anomaly-status" role="status">Loading explanation…</p>}>
                                    <StoryPanel storyKey={story.anomaly.id} request={{ anomaly_id: story.anomaly.id }} title={dimensionLabel(story.anomaly)}
                                        onClose={() => { setStory(null); groupOpener.current?.focus(); }}
                                        onShowTime={(start) => chooseMarker(start)}/>
                                </Suspense>
                            )}
                        </div>
                        <div className="timeline__density" aria-hidden="true">
                            <svg viewBox="0 0 1000 100" preserveAspectRatio="none">
                                {densityMarks}
                                <line className="timeline__cursor" x1={positionFraction(range, position) * 1000} x2={positionFraction(range, position) * 1000} y1="0" y2="100"/>
                            </svg>
                        </div>
                        <div className="timeline__axis" role="group" aria-label="Time axis in UTC">
                            {[0, 2500, 5000, 7500, 10000].map((step) => <time key={step} dateTime={positionAt(range, step)}>{formatTimelineTime(positionAt(range, step), true)}</time>)}
                        </div>
                        <div className="timeline__legend"><span><i className="timeline__swatch"/>Reports</span><span><i className="timeline__swatch timeline__swatch--event"/>Busy periods</span><span><i className="timeline__swatch timeline__swatch--position"/>Selected time</span><span><i className="timeline__swatch timeline__swatch--anomaly"/>Anomalies (size and color by severity)</span></div>
                        <p className="timeline__anomaly-status" role="status">{anomalyEvents.loading ? "Loading anomalies…" : anomalyEvents.error ? "" : `${countLabel(anomalyEvents.anomalies.length)} in this range${anomalyEvents.truncated ? ". Showing the newest 500; show less time to see all." : "."}`}</p>
                        {anomalyEvents.error && <p role="alert">{anomalyEvents.error}</p>}
                    </figure>
                    <div className="timeline__selection">
                        <div><span className="timeline__eyebrow">Selected replay time · UTC</span><p><strong><time dateTime={position}>{formatTimelineTime(position)}</time></strong></p></div>
                        <p>{selectedBucket ? `${selectedBucket.observation_count.toLocaleString()} reports in this interval` : "End of the selected range"}</p>
                    </div>
                    <label htmlFor={`${labelId}-position`}>Choose a replay time</label>
                    <input id={`${labelId}-position`} type="range" min="0" max={SLIDER_STEPS} step="1" value={Math.round(positionFraction(range, position) * SLIDER_STEPS)} aria-valuetext={`${formatTimelineTime(position)} UTC`} aria-describedby={descriptionId} onChange={(event) => timeline.seek(positionAt(range, Number(event.target.value)))}/>
                    <div className="timeline__actions" role="group" aria-label="Replay controls">
                        <button className="secondary-button" type="button" disabled={timeline.controlling} onClick={() => timeline.seek(range.start_time)}>Beginning</button>
                        <button className="secondary-button" type="button" disabled={!timeline.replay || timeline.seeking || !timeline.streamConnected || timeline.replay.state === "completed"} aria-disabled={timeline.controlling || undefined} onClick={() => { if (!timeline.controlling) void timeline.control(timeline.replay?.state === "playing" ? "pause" : "play"); }}>{timeline.replay?.state === "playing" ? "Pause" : "Play"}</button>
                        <button className="secondary-button" type="button" disabled={timeline.controlling} onClick={() => timeline.seek(range.end_time)}>End</button>
                        <label htmlFor={`${labelId}-speed`}>Speed</label>
                        <select id={`${labelId}-speed`} value={timeline.replay?.speed ?? 1} disabled={!timeline.replay || timeline.seeking || timeline.controlling} onChange={(event) => void timeline.control("speed", Number(event.target.value))}>
                            <option value={1}>Real time</option><option value={60}>1 minute / second</option><option value={3600}>1 hour / second</option>
                        </select>
                    </div>
                    <p id={descriptionId} className="timeline__guidance">Drag the slider or use arrow keys to choose when replay starts. Home selects the beginning; End selects the end. Then press Play to advance the timeline.</p>
                    <p>{timeline.seeking ? "Setting replay time…" : timeline.replay ? `${timeline.replay.state === "playing" ? "Playing" : "Replay time set to"} ${formatTimelineTime(timeline.replay.position)} UTC${timeline.replay.state === "completed" ? " · end of history" : ""}` : "Choose a time to enable Play."}</p>
                    {/* Announced on changes of state only: the visible line above changes with every frame while playing. */}
                    <p className="visually-hidden" role="status" aria-live="polite">{replayAnnouncement(timeline.seeking, timeline.replay)}</p>
                    {timeline.seekError && <p role="alert">{timeline.seekError} <button className="secondary-button" type="button" onClick={() => timeline.seek(position)}>Retry seek</button></p>}
                    {timeline.replay && !timeline.streamConnected && <p role="status">{timeline.replay.state === "playing" ? "Buffering: reconnecting to replay…" : "Connecting replay… Play will be available when connected."}</p>}
                    {timeline.replay ? (<div className="timeline__notice timeline__replay-view">
                            <p>{replayLoading ? "Loading reports before the selected time…" : `The globe is showing ${replayCount.toLocaleString()} report${replayCount === 1 ? "" : "s"} from the ${formatWindowDuration(trailingWindow(timeline.replay.position, timeline.replay.speed))} before the replay time.`}</p>
                            {replaySampled && !replayLoading && <p>Playback is moving through more reports than the globe can draw, so each step shows only the newest 500. Choose a slower speed to see them all.</p>}
                            {replayError && <p role="alert">{replayError}</p>}
                            <button className="secondary-button" type="button" disabled={timeline.seeking || timeline.controlling} onClick={timeline.goLive}>Return to live</button>
                        </div>) : <p className="timeline__notice">The globe shows live activity. Choose a replay time to show historical reports on the globe.</p>}
                    <section className="timeline__events" aria-label="Busy periods">
                        <h3>Busy periods</h3><p>Select a period to set the replay time.</p>
                        {data.events.length ? <ul>{data.events.map((event) => <li key={`${event.source}:${event.id}`}><button className="secondary-button" type="button" onClick={() => chooseMarker(event.start_time)}><strong>{formatTimelineTime(event.start_time)} UTC</strong><span>{event.label}{event.observation_count !== null ? ` · ${event.observation_count.toLocaleString()} reports` : ""}</span></button></li>)}</ul> : <p>No unusually busy periods in this time range.</p>}
                        {data.next_event_cursor && <button className="secondary-button" type="button" disabled={timeline.markersLoading} onClick={() => void timeline.moreMarkers()}>{timeline.markersLoading ? "Loading periods…" : "Load more periods"}</button>}
                        {timeline.markerError && <p role="alert">{timeline.markerError} Refresh the timeline to try again.</p>}
                    </section>
                    <details><summary>Report counts by time</summary><div className="timeline__table-scroll"><table><caption>Reception reports in each interval (UTC)</caption><thead><tr><th scope="col">From</th><th scope="col">To</th><th scope="col">Reports</th></tr></thead><tbody>{data.buckets.map((bucket) => <tr key={bucket.start_time}><td>{formatTimelineTime(bucket.start_time)}</td><td>{formatTimelineTime(bucket.end_time)}</td><td>{bucket.observation_count.toLocaleString()}</td></tr>)}</tbody></table></div></details>
                    <p className="timeline__footnote">{data.density_coverage === "band_resolved_observations" ? "Only reports with an identified radio band are counted." : "All reception reports are counted."} {data.aggregation_status === "unknown" && "Historical totals may still be updating."}</p>
                </>)}
            {!range && <button className="secondary-button" type="button" disabled={timeline.loading} onClick={timeline.refresh}>Refresh timeline</button>}
        </section>);
    return expanded ? createPortal(<dialog ref={dialog} className="timeline-dialog" aria-labelledby={labelId} onCancel={(event) => { event.preventDefault(); setExpanded(false); }}>{panel}</dialog>, document.body) : panel;
}
