import { describe, expect, it } from "vitest";
import { SignalArcCollection } from "../globe/rendering/SignalArcCollection";
import { StationCollection } from "../globe/rendering/StationCollection";
import type { SignalPath } from "../globe/types/signalPath";
import type { Station } from "../globe/types/station";
import { adaptObservationsForVisualization } from "../globe/utilities/observationVisualizationAdapter";
import { mergeReplayObservations } from "../replay/replayBuffer";
import { observationFixture } from "../timeline/testFixtures";
import { summarizeSamples } from "./profiler";

function makeStations(count: number): Station[] {
    return Array.from({ length: count }, (_, index) => ({
        id: `station-${index}`,
        callsign: `K${index}TST`,
        latitude: ((index * 17) % 140) - 70,
        longitude: ((index * 31) % 340) - 170,
    }));
}

function makePaths(count: number): SignalPath[] {
    return Array.from({ length: count }, (_, index) => ({
        id: `path-${index}`,
        source: {
            latitude: ((index * 13) % 120) - 60,
            longitude: ((index * 29) % 320) - 160,
        },
        target: {
            latitude: ((index * 19) % 120) - 60,
            longitude: ((index * 37) % 320) - 160,
        },
        strength: (index % 10) / 10,
    }));
}

describe("frontend rendering and replay benchmarks (Story 6.5)", () => {
    it("updates 500 stations across 30 frames with 1 shared geometry and low CPU cost", () => {
        const collection = new StationCollection();
        const stations = makeStations(500);
        collection.setStations(stations);

        const sharedGeometry = collection.getMarker("station-0")?.geometry;
        expect(sharedGeometry).toBeDefined();
        expect(collection.getMarker("station-499")?.geometry).toBe(sharedGeometry);

        const samples: number[] = [];
        for (let frame = 0; frame < 30; frame += 1) {
            const start = performance.now();
            collection.setStations(stations);
            samples.push(performance.now() - start);
        }

        const summary = summarizeSamples(samples);
        expect(collection.getMarker("station-0")?.geometry).toBe(sharedGeometry);
        expect(summary.p95Ms).toBeLessThan(10);

        collection.dispose();
    });

    it("updates 500 signal arcs with unchanged endpoints without rebuilding BufferGeometry", () => {
        const collection = new SignalArcCollection();
        const paths = makePaths(500);
        collection.setPaths(paths);

        const initialGeometries = paths.map((path) => collection.getArc(path.id)?.geometry);
        const strengthShifted = paths.map((path, index) => ({
            ...path,
            strength: ((index + 3) % 10) / 10,
        }));

        const samples: number[] = [];
        for (let frame = 0; frame < 20; frame += 1) {
            const batch = frame % 2 === 0 ? strengthShifted : paths;
            const start = performance.now();
            collection.setPaths(batch);
            samples.push(performance.now() - start);
        }

        const summary = summarizeSamples(samples);
        for (let index = 0; index < paths.length; index += 1) {
            expect(collection.getArc(paths[index].id)?.geometry).toBe(initialGeometries[index]);
        }
        expect(summary.p95Ms).toBeLessThan(15);

        collection.dispose();
    });

    it("merges 500-observation replay windows across 100 frames within tight latency budgets", () => {
        const baseMs = Date.parse("2026-06-01T12:00:00Z");
        let buffer = Array.from({ length: 500 }, (_, index) =>
            observationFixture(index + 1, new Date(baseMs + index * 1000).toISOString()),
        );

        const noopSamples: number[] = [];
        const incrementalSamples: number[] = [];

        for (let tick = 0; tick < 50; tick += 1) {
            const position = new Date(baseMs + (500 + tick) * 1000).toISOString();

            const startNoop = performance.now();
            const unchanged = mergeReplayObservations(buffer, [], position, 1);
            noopSamples.push(performance.now() - startNoop);
            expect(unchanged).toBe(buffer);

            const incoming = [
                observationFixture(1000 + tick, position),
                observationFixture(2000 + tick, position),
            ];
            const startInc = performance.now();
            buffer = mergeReplayObservations(buffer, incoming, position, 1);
            incrementalSamples.push(performance.now() - startInc);
        }

        const noopSummary = summarizeSamples(noopSamples);
        const incSummary = summarizeSamples(incrementalSamples);
        expect(buffer).toHaveLength(500);
        expect(noopSummary.p95Ms).toBeLessThan(2);
        expect(incSummary.p95Ms).toBeLessThan(15);
    });

    it("adapts 500 observations for globe visualization within interactive frame budget", () => {
        const baseMs = Date.parse("2026-06-01T12:00:00Z");
        const observations = Array.from({ length: 500 }, (_, index) => ({
            id: index + 1,
            provider_id: 1,
            sequence_number: index + 1,
            sender_callsign: `K${index % 120}TX`,
            receiver_callsign: `W${index % 80}RX`,
            sender_grid: "DM26",
            receiver_grid: "FN31",
            frequency_hz: 14_074_000,
            band: "20m",
            mode: "FT8",
            snr_db: -10 + (index % 15),
            observed_at: new Date(baseMs + index * 1000).toISOString(),
            transmitted_at: null,
        }));

        const samples: number[] = [];
        for (let run = 0; run < 10; run += 1) {
            const start = performance.now();
            const viz = adaptObservationsForVisualization(observations);
            samples.push(performance.now() - start);
            expect(viz.stations.length).toBeGreaterThan(0);
            expect(viz.signalPaths.length).toBeGreaterThan(0);
        }

        const summary = summarizeSamples(samples);
        expect(summary.p95Ms).toBeLessThan(25);
    });
});
