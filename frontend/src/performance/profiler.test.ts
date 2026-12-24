import { describe, expect, it } from "vitest";
import {
    collectInitialLoadMetrics,
    evaluatePerformanceBudget,
    FrameBudgetTracker,
    ReplayLatencyRecorder,
    summarizeSamples,
} from "./profiler";

describe("performance profiler utilities", () => {
    it("summarizes latency samples with percentiles", () => {
        expect(summarizeSamples([])).toEqual({
            count: 0,
            minMs: 0,
            maxMs: 0,
            meanMs: 0,
            p50Ms: 0,
            p95Ms: 0,
            p99Ms: 0,
        });

        const summary = summarizeSamples([10, 4, 2, 20, 8, 6, 12, 16, 14, 18]);
        expect(summary.count).toBe(10);
        expect(summary.minMs).toBe(2);
        expect(summary.maxMs).toBe(20);
        expect(summary.meanMs).toBe(11);
        expect(summary.p50Ms).toBe(10);
        expect(summary.p95Ms).toBe(20);
        expect(summary.p99Ms).toBe(20);
    });

    it("collects navigation, paint, and resource transfer metrics", () => {
        const fakePerformance = {
            getEntriesByType(type: string) {
                if (type === "navigation") {
                    return [
                        {
                            startTime: 0,
                            domContentLoadedEventEnd: 410,
                            loadEventEnd: 680,
                            transferSize: 1200,
                        },
                    ] as unknown as PerformanceEntryList;
                }
                if (type === "paint") {
                    return [
                        { name: "first-paint", startTime: 220 },
                        { name: "first-contentful-paint", startTime: 290 },
                    ] as unknown as PerformanceEntryList;
                }
                if (type === "resource") {
                    return [
                        { transferSize: 120_000 },
                        { transferSize: 45_000 },
                    ] as unknown as PerformanceEntryList;
                }
                return [] as unknown as PerformanceEntryList;
            },
        };

        const metrics = collectInitialLoadMetrics(fakePerformance);
        expect(metrics).toEqual({
            domContentLoadedMs: 410,
            loadEventMs: 680,
            firstPaintMs: 220,
            firstContentfulPaintMs: 290,
            transferBytes: 166_200,
            resourceCount: 2,
        });
    });

    it("tracks frame budgets, dropped frames, and jank windows", () => {
        const tracker = new FrameBudgetTracker(5);
        tracker.recordFrame(12);
        tracker.recordFrame(16);
        tracker.recordFrame(22);
        tracker.recordFrame(55);
        tracker.recordFrame(15);
        tracker.recordFrame(-1);

        const report = tracker.report();
        expect(report.sampleCount).toBe(5);
        expect(report.droppedFrames).toBe(2);
        expect(report.jankFrames).toBe(1);
        expect(report.averageFps).toBeCloseTo(1000 / 24, 2);

        tracker.reset();
        expect(tracker.report().sampleCount).toBe(0);
    });

    it("records bounded replay merge latency samples", () => {
        const recorder = new ReplayLatencyRecorder(3);
        recorder.record(1.2, 120);
        recorder.record(2.5, 450);
        recorder.record(1.8, 500);
        recorder.record(0.9, 320);

        const result = recorder.summary();
        expect(result.latency.count).toBe(3);
        expect(result.latency.minMs).toBe(0.9);
        expect(result.maxObservationCount).toBe(500);

        recorder.reset();
        expect(recorder.summary().latency.count).toBe(0);
    });

    it("evaluates performance budgets cleanly", () => {
        const pass = evaluatePerformanceBudget([
            { metric: "entry_js_gzip", actual: 75, budget: 100, unit: "kB" },
            { metric: "earth_texture", actual: 220, budget: 350, unit: "kB" },
        ]);
        expect(pass.passed).toBe(true);

        const fail = evaluatePerformanceBudget([
            { metric: "entry_js_gzip", actual: 239, budget: 120, unit: "kB" },
        ]);
        expect(fail.passed).toBe(false);
        expect(fail.checks[0].passed).toBe(false);
    });
});
