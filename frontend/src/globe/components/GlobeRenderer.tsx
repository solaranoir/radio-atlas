import { useDeferredValue, useMemo, useRef } from "react";
import { CONTENT_ID } from "../../SkipLink";
import { GlobeReportsTable } from "./GlobeReportsTable";
import { GlobeAnomalyOverlay } from "../../anomalies/GlobeAnomalyOverlay";
import { useGlobeAnomalies } from "../../anomalies/useGlobeAnomalies";
import { globeSource } from "../../replay/globeSource";
import { useReplayStore } from "../../replay/replayStore";
import { formatTimelineTime } from "../../timeline/presentation";
import { TimelineScrubber } from "../../timeline/TimelineScrubber";

import { filterObservations } from "../filters/filterObservations";
import { useGlobeRenderer } from "../hooks/useGlobeRenderer";
import { useReducedMotionPreference } from "../hooks/useReducedMotionPreference";
import { useObservations } from "../hooks/useObservations";
import { useSolarWeather } from "../hooks/useSolarWeather";
import type { GlobeLayerId } from "../layers/globeLayer";
import type { RenderingPerformanceSnapshot } from "../rendering/RenderingPerformanceMonitor";
import { adaptObservationsForVisualization } from "../utilities/observationVisualizationAdapter";
import { useGlobeStore } from "../state/globeStore";
import { FilterPanel } from "./FilterPanel";
import { AppNav } from "../../AppNav";
import { GlobeLayout } from "./GlobeLayout";
import { NextHoursCard } from "../../forecasts/NextHoursCard";
import { InformationPanel } from "./InformationPanel";
import { LayerControls } from "./LayerControls";
import { MotionPreferenceControl } from "./MotionPreferenceControl";

function logPerformanceSnapshotInDev(
    snapshot: RenderingPerformanceSnapshot,
): void {
    if (!import.meta.env.DEV) {
        return;
    }

    console.table(snapshot);
}

export function GlobeRenderer() {
    const containerRef = useRef<HTMLDivElement | null>(null);

    const reducedMotion = useReducedMotionPreference();

    const { snapshot: solarWeather } = useSolarWeather();

    const filters = useGlobeStore((state) => state.filters);

    const setFilters = useGlobeStore((state) => state.setFilters);

    const selection = useGlobeStore((state) => state.selection);

    const setSelection = useGlobeStore((state) => state.setSelection);

    const setCamera = useGlobeStore((state) => state.setCamera);

    const setLayerActive = useGlobeStore((state) => state.setLayerActive);

    const anomaliesVisible = useGlobeStore((state) =>
        state.activeLayers.has("anomalies"),
    );

    const handleLayerVisibilityChange = (
        layerId: GlobeLayerId,
        visible: boolean,
    ) => {
        setLayerVisible(layerId, visible);

        setLayerActive(layerId, visible);
    };

    const handleGlobeKeyDown = (
        event: React.KeyboardEvent<HTMLDivElement>,
    ): void => {
        const rotationStep = Math.PI / 36;

        switch (event.key) {
            case "ArrowLeft":
                event.preventDefault();
                rotateCamera(-rotationStep, 0);
                break;

            case "ArrowRight":
                event.preventDefault();
                rotateCamera(rotationStep, 0);
                break;

            case "ArrowUp":
                event.preventDefault();
                rotateCamera(0, -rotationStep);
                break;

            case "ArrowDown":
                event.preventDefault();
                rotateCamera(0, rotationStep);
                break;

            case "+":
            case "=":
                event.preventDefault();
                zoomCamera(0.9);
                break;

            case "-":
                event.preventDefault();
                zoomCamera(1.1);
                break;

            case "Enter":
                event.preventDefault();
                selectAtViewportCenter();
                break;

            case "Escape":
                event.preventDefault();
                clearCurrentSelection();
                break;
        }
    };

    const { observations: liveObservations } = useObservations();

    // During replay the timeline fills this buffer from replay frames.
    const replayMode = useReplayStore((state) => state.mode);
    const replayPosition = useReplayStore((state) => state.position);
    const replayObservations = useReplayStore((state) => state.observations);

    // During replay the time-range filter counts back from the replay time.
    const { observations, now } = useMemo(
        () =>
            globeSource(liveObservations, {
                mode: replayMode,
                position: replayPosition,
                observations: replayObservations,
            }),
        [liveObservations, replayMode, replayPosition, replayObservations],
    );

    const filteredObservations = useMemo(
        () => filterObservations(observations, filters, now),
        [observations, filters, now],
    );

    // Detector events (Story 5.4 API): active at the replay time, or recent when live.
    const globeAnomalies = useGlobeAnomalies(
        replayMode,
        replayPosition,
        observations,
    );

    const anomalies = globeAnomalies.markers;

    const deferredObservations = useDeferredValue(filteredObservations);

    const observationVisualization = useMemo(
        () => adaptObservationsForVisualization(deferredObservations),
        [deferredObservations],
    );

    const {
        resetCamera,
        setLayerVisible,
        rotateCamera,
        zoomCamera,
        selectAtViewportCenter,
        clearCurrentSelection,
    } = useGlobeRenderer(
        containerRef,
        solarWeather,
        anomalies,
        observationVisualization,
        selection,
        setSelection,
        setCamera,
        logPerformanceSnapshotInDev,
        reducedMotion,
    );

    return (
        <GlobeLayout
            header={
                <div className="app-brand">
                    {/* Every view has an h1; this one's is for screen readers. */}
                    <h1 className="visually-hidden">Globe</h1>
                    <div className="app-brand__title">SolaraSphere</div>

                    <div className="app-brand__subtitle">Radio Atlas</div>
                </div>
            }
            navigation={<AppNav current="globe" />}
            sidebar={
                <>
                    <section className="control-section">
                        <div className="control-section__heading">
                            Navigation
                        </div>

                        <button
                            type="button"
                            className="secondary-button"
                            onClick={resetCamera}
                        >
                            Reset camera
                        </button>
                    </section>

                    <section className="control-section">
                        <MotionPreferenceControl />
                    </section>
                    <section className="control-section">
                        <FilterPanel filters={filters} onChange={setFilters} />
                    </section>

                    <section className="control-section">
                        <LayerControls
                            onVisibilityChange={handleLayerVisibilityChange}
                        />
                    </section>
                </>
            }
            workspace={
                <>
                    <div
                        ref={containerRef}
                        id={CONTENT_ID}
                        className="globe-container"
                        tabIndex={0}
                        role="application"
                        aria-label="Interactive radio weather globe"
                        aria-describedby="globe-keys"
                        onKeyDown={handleGlobeKeyDown}
                    />
                    {/* Enter selects what's under this marker, so show it while the globe has focus. */}
                    <div className="globe-reticle" aria-hidden="true" />
                    <p id="globe-keys" className="globe-keys">
                        <span>Keyboard:</span> arrow keys rotate · <kbd>+</kbd> <kbd>−</kbd> zoom · <kbd>Enter</kbd> selects the path at the centre marker · <kbd>Esc</kbd> clears
                    </p>

                    {anomaliesVisible && (
                        <GlobeAnomalyOverlay
                            anomalies={globeAnomalies.active}
                            heading={globeAnomalies.heading}
                            error={globeAnomalies.error}
                            unplaced={globeAnomalies.unplaced}
                        />
                    )}
                </>
            }
            rightPanel={
                <>
                    <InformationPanel
                        selection={selection}
                        observationCount={filteredObservations.length}
                        anomalyCount={globeAnomalies.active.length}
                    />
                    <GlobeReportsTable observations={filteredObservations} />
                    <NextHoursCard band={filters.band} mode={filters.mode} />
                </>
            }
            bottomPanel={
                <>
                <TimelineScrubber />
                <div className="activity-panel">
                    <h2>Activity</h2>

                    <p className="activity-panel__mode" role="status">
                        {replayMode === "replay" && replayPosition
                            ? `Replay · ${formatTimelineTime(replayPosition)} UTC`
                            : "Live"}
                    </p>

                    <div className="activity-panel__stats">
                        <span>
                            <strong>{filteredObservations.length}</strong> of{" "}
                            {observations.length} observations
                        </span>

                        <span>
                            <strong>{globeAnomalies.active.length}</strong> anomalies
                        </span>
                    </div>
                </div>
                </>
            }
        />
    );
}
