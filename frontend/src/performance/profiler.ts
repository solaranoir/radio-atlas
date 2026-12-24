/**
 * Lightweight frontend performance profiling and budget evaluation helpers
 * for Phase 5 Epic 6 (#219 / Story 6.1 #220).
 */

export interface LatencySummary {
    count: number;
    minMs: number;
    maxMs: number;
    meanMs: number;
    p50Ms: number;
    p95Ms: number;
    p99Ms: number;
}

export interface InitialLoadMetrics {
    domContentLoadedMs: number | null;
    loadEventMs: number | null;
    firstPaintMs: number | null;
    firstContentfulPaintMs: number | null;
    transferBytes: number;
    resourceCount: number;
}

export interface FrameBudgetReport {
    sampleCount: number;
    averageFps: number;
    droppedFrames: number;
    jankFrames: number;
    latency: LatencySummary;
}

export interface BudgetCheck {
    metric: string;
    actual: number;
    budget: number;
    unit: string;
    passed: boolean;
}

export interface BudgetEvaluation {
    passed: boolean;
    checks: BudgetCheck[];
}

export const FRAME_BUDGET_60FPS_MS = 1000 / 60;
export const JANK_FRAME_THRESHOLD_MS = 50;

function percentile(sorted: readonly number[], p: number): number {
    if (sorted.length === 0) {
        return 0;
    }
    const index = Math.min(
        sorted.length - 1,
        Math.max(0, Math.ceil((p / 100) * sorted.length) - 1),
    );
    return sorted[index];
}

export function summarizeSamples(samples: readonly number[]): LatencySummary {
    if (samples.length === 0) {
        return {
            count: 0,
            minMs: 0,
            maxMs: 0,
            meanMs: 0,
            p50Ms: 0,
            p95Ms: 0,
            p99Ms: 0,
        };
    }

    const sorted = [...samples].sort((a, b) => a - b);
    let total = 0;
    for (const sample of sorted) {
        total += sample;
    }

    return {
        count: sorted.length,
        minMs: sorted[0],
        maxMs: sorted[sorted.length - 1],
        meanMs: total / sorted.length,
        p50Ms: percentile(sorted, 50),
        p95Ms: percentile(sorted, 95),
        p99Ms: percentile(sorted, 99),
    };
}

export function collectInitialLoadMetrics(
    perf: Pick<Performance, "getEntriesByType"> | undefined = typeof performance !== "undefined"
        ? performance
        : undefined,
): InitialLoadMetrics {
    if (!perf || typeof perf.getEntriesByType !== "function") {
        return {
            domContentLoadedMs: null,
            loadEventMs: null,
            firstPaintMs: null,
            firstContentfulPaintMs: null,
            transferBytes: 0,
            resourceCount: 0,
        };
    }

    const navEntries = perf.getEntriesByType("navigation") as PerformanceNavigationTiming[];
    const nav = navEntries[0];
    const paintEntries = perf.getEntriesByType("paint");
    const firstPaint = paintEntries.find((entry) => entry.name === "first-paint");
    const fcp = paintEntries.find((entry) => entry.name === "first-contentful-paint");
    const resources = perf.getEntriesByType("resource") as PerformanceResourceTiming[];

    let transferBytes = nav?.transferSize ?? 0;
    for (const resource of resources) {
        transferBytes += resource.transferSize ?? 0;
    }

    return {
        domContentLoadedMs: nav ? Math.max(0, nav.domContentLoadedEventEnd - nav.startTime) : null,
        loadEventMs: nav ? Math.max(0, nav.loadEventEnd - nav.startTime) : null,
        firstPaintMs: firstPaint ? firstPaint.startTime : null,
        firstContentfulPaintMs: fcp ? fcp.startTime : null,
        transferBytes,
        resourceCount: resources.length,
    };
}

export class FrameBudgetTracker {
    private readonly maxSamples: number;
    private readonly samples: number[] = [];

    constructor(maxSamples = 300) {
        this.maxSamples = Math.max(1, maxSamples);
    }

    recordFrame(durationMs: number): void {
        if (!Number.isFinite(durationMs) || durationMs < 0) {
            return;
        }
        if (this.samples.length >= this.maxSamples) {
            this.samples.shift();
        }
        this.samples.push(durationMs);
    }

    report(): FrameBudgetReport {
        const latency = summarizeSamples(this.samples);
        let droppedFrames = 0;
        let jankFrames = 0;
        for (const ms of this.samples) {
            if (ms > FRAME_BUDGET_60FPS_MS) {
                droppedFrames += 1;
            }
            if (ms > JANK_FRAME_THRESHOLD_MS) {
                jankFrames += 1;
            }
        }
        const averageFps = latency.meanMs > 0 ? 1000 / latency.meanMs : 0;
        return {
            sampleCount: this.samples.length,
            averageFps,
            droppedFrames,
            jankFrames,
            latency,
        };
    }

    reset(): void {
        this.samples.length = 0;
    }
}

export class ReplayLatencyRecorder {
    private readonly maxSamples: number;
    private readonly mergeDurations: number[] = [];
    private readonly observationCounts: number[] = [];

    constructor(maxSamples = 200) {
        this.maxSamples = Math.max(1, maxSamples);
    }

    record(durationMs: number, observationCount: number): void {
        if (!Number.isFinite(durationMs) || durationMs < 0) {
            return;
        }
        if (this.mergeDurations.length >= this.maxSamples) {
            this.mergeDurations.shift();
            this.observationCounts.shift();
        }
        this.mergeDurations.push(durationMs);
        this.observationCounts.push(Math.max(0, observationCount));
    }

    summary(): { latency: LatencySummary; maxObservationCount: number } {
        let maxObservationCount = 0;
        for (const count of this.observationCounts) {
            if (count > maxObservationCount) {
                maxObservationCount = count;
            }
        }
        return {
            latency: summarizeSamples(this.mergeDurations),
            maxObservationCount,
        };
    }

    reset(): void {
        this.mergeDurations.length = 0;
        this.observationCounts.length = 0;
    }
}

export function evaluatePerformanceBudget(
    checks: readonly { metric: string; actual: number; budget: number; unit: string }[],
): BudgetEvaluation {
    const evaluated = checks.map((item) => ({
        ...item,
        passed: item.actual <= item.budget,
    }));
    return {
        passed: evaluated.every((item) => item.passed),
        checks: evaluated,
    };
}
