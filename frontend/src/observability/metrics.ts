/**
 * Frontend Real User Monitoring (RUM) performance collector (Phase 5 Story 2.2).
 *
 * Captures native browser Web Vitals (TTFB, FCP, LCP, CLS, INP), sampled globe
 * FPS, and client-side API fetch timings, batching them to
 * POST /api/v1/observability/rum using navigator.sendBeacon / keepalive fetch.
 *
 * Gated behind VITE_OBSERVABILITY_RUM_ENABLED=true so development and offline
 * tests emit zero background beacons unless explicitly opted in. Never throws
 * into UI code paths.
 */

import { withTraceHeaders } from "./tracing";

export type FrontendView = "globe" | "statistics" | "forecasts" | "other";
export type WebVitalMsName = "LCP" | "INP" | "FCP" | "TTFB";
export type FrontendApiGroup =
  | "observations"
  | "solar_conditions"
  | "timeline"
  | "replay"
  | "statistics"
  | "anomalies"
  | "forecasts"
  | "qso_stories"
  | "sentinel"
  | "other";

export interface RumMetricSample {
  kind: "web_vital" | "cls" | "fps" | "api_call";
  view: FrontendView;
  value: number;
  metric_name?: WebVitalMsName;
  endpoint_group?: FrontendApiGroup;
  outcome?: "ok" | "error";
}

export interface RumCollectorOptions {
  apiBaseUrl?: string;
  enabled?: boolean;
  maxBatchSize?: number;
  getView?: () => FrontendView;
}

const DEFAULT_API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

const MAX_BATCH_LIMIT = 25;

export function inferCurrentView(hash: string): FrontendView {
  const cleaned = hash.replace(/^#\/?/, "").split("?")[0] ?? "";
  if (cleaned === "" || cleaned === "globe") return "globe";
  if (cleaned === "statistics") return "statistics";
  if (cleaned === "forecasts") return "forecasts";
  return "other";
}

export function classifyEndpointGroup(path: string): FrontendApiGroup {
  if (path.includes("/observations")) return "observations";
  if (path.includes("/solar-conditions")) return "solar_conditions";
  if (path.includes("/timeline")) return "timeline";
  if (path.includes("/replay")) return "replay";
  if (path.includes("/statistics")) return "statistics";
  if (path.includes("/anomalies")) return "anomalies";
  if (path.includes("/forecasts")) return "forecasts";
  if (path.includes("/qso-stories")) return "qso_stories";
  if (path.includes("/sentinel")) return "sentinel";
  return "other";
}

export class FrontendMetricsCollector {
  private readonly endpointUrl: string;
  private readonly enabled: boolean;
  private readonly maxBatchSize: number;
  private readonly getView: () => FrontendView;
  private queue: RumMetricSample[] = [];
  private observers: PerformanceObserver[] = [];
  private clsTotal = 0;
  private started = false;

  constructor(options: RumCollectorOptions = {}) {
    const base = options.apiBaseUrl ?? DEFAULT_API_BASE_URL;
    this.endpointUrl = new URL("/api/v1/observability/rum", base).toString();
    this.enabled =
      options.enabled ??
      import.meta.env.VITE_OBSERVABILITY_RUM_ENABLED === "true";
    this.maxBatchSize = Math.min(
      Math.max(options.maxBatchSize ?? 10, 1),
      MAX_BATCH_LIMIT,
    );
    this.getView =
      options.getView ??
      (() =>
        typeof window !== "undefined"
          ? inferCurrentView(window.location.hash)
          : "other");
  }

  get isEnabled(): boolean {
    return this.enabled;
  }

  get pendingCount(): number {
    return this.queue.length;
  }

  record(sample: RumMetricSample): void {
    if (!this.enabled) return;
    if (!Number.isFinite(sample.value) || sample.value < 0) return;
    this.queue.push(sample);
    if (this.queue.length >= this.maxBatchSize) {
      this.flush();
    }
  }

  recordWebVital(metricName: WebVitalMsName, valueMs: number): void {
    this.record({
      kind: "web_vital",
      metric_name: metricName,
      view: this.getView(),
      value: Math.round(valueMs * 10) / 10,
    });
  }

  recordCls(score: number): void {
    this.record({
      kind: "cls",
      view: this.getView(),
      value: Math.round(score * 10000) / 10000,
    });
  }

  recordGlobeFps(fps: number): void {
    this.record({
      kind: "fps",
      view: this.getView(),
      value: Math.round(fps * 10) / 10,
    });
  }

  recordApiCall(
    path: string,
    durationMs: number,
    outcome: "ok" | "error",
  ): void {
    this.record({
      kind: "api_call",
      view: this.getView(),
      endpoint_group: classifyEndpointGroup(path),
      outcome,
      value: Math.round(durationMs * 10) / 10,
    });
  }

  flush(): boolean {
    if (!this.enabled || this.queue.length === 0) return false;
    const batch = this.queue.splice(0, MAX_BATCH_LIMIT);
    const body = JSON.stringify({ samples: batch });

    try {
      if (
        typeof navigator !== "undefined" &&
        typeof navigator.sendBeacon === "function"
      ) {
        const blob = new Blob([body], { type: "application/json" });
        if (navigator.sendBeacon(this.endpointUrl, blob)) {
          return true;
        }
      }
      if (typeof fetch === "function") {
        void fetch(this.endpointUrl, {
          method: "POST",
          headers: withTraceHeaders({ "Content-Type": "application/json" }),
          body,
          keepalive: true,
        }).catch(() => undefined);
        return true;
      }
    } catch {
      // Telemetry failures must never disrupt the UI.
    }
    return false;
  }

  start(): () => void {
    if (!this.enabled || this.started || typeof window === "undefined") {
      return () => undefined;
    }
    this.started = true;

    this.captureNavigationTtfb();
    this.observeEntryType("paint", (entries) => {
      for (const entry of entries) {
        if (entry.name === "first-contentful-paint") {
          this.recordWebVital("FCP", entry.startTime);
        }
      }
    });
    this.observeEntryType("largest-contentful-paint", (entries) => {
      const last = entries[entries.length - 1];
      if (last) {
        this.recordWebVital("LCP", last.startTime);
      }
    });
    this.observeEntryType("layout-shift", (entries) => {
      for (const entry of entries) {
        const shift = entry as PerformanceEntry & {
          value?: number;
          hadRecentInput?: boolean;
        };
        if (!shift.hadRecentInput && typeof shift.value === "number") {
          this.clsTotal += shift.value;
        }
      }
    });
    this.observeEntryType("event", (entries) => {
      for (const entry of entries) {
        if (entry.duration > 0) {
          this.recordWebVital("INP", entry.duration);
        }
      }
    });

    const onVisibilityChange = () => {
      if (document.visibilityState === "hidden") {
        if (this.clsTotal > 0) {
          this.recordCls(this.clsTotal);
          this.clsTotal = 0;
        }
        this.flush();
      }
    };
    const onPageHide = () => {
      if (this.clsTotal > 0) {
        this.recordCls(this.clsTotal);
        this.clsTotal = 0;
      }
      this.flush();
    };

    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("pagehide", onPageHide);

    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("pagehide", onPageHide);
      for (const observer of this.observers) {
        observer.disconnect();
      }
      this.observers = [];
      this.started = false;
    };
  }

  private captureNavigationTtfb(): void {
    if (
      typeof performance === "undefined" ||
      typeof performance.getEntriesByType !== "function"
    ) {
      return;
    }
    const navEntries = performance.getEntriesByType("navigation");
    const first = navEntries[0] as
      | (PerformanceEntry & { responseStart?: number })
      | undefined;
    if (first && typeof first.responseStart === "number" && first.responseStart > 0) {
      this.recordWebVital("TTFB", first.responseStart);
    }
  }

  private observeEntryType(
    type: string,
    handler: (entries: PerformanceEntryList) => void,
  ): void {
    if (typeof PerformanceObserver === "undefined") return;
    try {
      const observer = new PerformanceObserver((list) => {
        handler(list.getEntries());
      });
      observer.observe({ type, buffered: true });
      this.observers.push(observer);
    } catch {
      // Browser/environment does not support this entry type.
    }
  }
}

export const frontendMetrics = new FrontendMetricsCollector();
