// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  FrontendMetricsCollector,
  classifyEndpointGroup,
  inferCurrentView,
} from "./metrics";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("inferCurrentView", () => {
  it("maps hash routes to low-cardinality view names", () => {
    expect(inferCurrentView("")).toBe("globe");
    expect(inferCurrentView("#/")).toBe("globe");
    expect(inferCurrentView("#/globe?band=20m")).toBe("globe");
    expect(inferCurrentView("#/statistics")).toBe("statistics");
    expect(inferCurrentView("#/forecasts")).toBe("forecasts");
    expect(inferCurrentView("#/unknown-route")).toBe("other");
  });
});

describe("classifyEndpointGroup", () => {
  it("groups API paths without leaking path parameters", () => {
    expect(classifyEndpointGroup("/api/v1/observations")).toBe("observations");
    expect(classifyEndpointGroup("/api/v1/solar-conditions")).toBe("solar_conditions");
    expect(classifyEndpointGroup("/api/v1/timeline/summary")).toBe("timeline");
    expect(classifyEndpointGroup("/api/v1/replay/sessions/abc")).toBe("replay");
    expect(classifyEndpointGroup("/api/v1/statistics/bands")).toBe("statistics");
    expect(classifyEndpointGroup("/api/v1/anomalies")).toBe("anomalies");
    expect(classifyEndpointGroup("/api/v1/forecasts/current")).toBe("forecasts");
    expect(classifyEndpointGroup("/api/v1/qso-stories/123")).toBe("qso_stories");
    expect(classifyEndpointGroup("/api/v1/sentinel/status")).toBe("sentinel");
    expect(classifyEndpointGroup("/health")).toBe("other");
  });
});

describe("FrontendMetricsCollector", () => {
  it("does nothing when disabled", () => {
    const collector = new FrontendMetricsCollector({ enabled: false });
    collector.recordWebVital("LCP", 1200);
    expect(collector.isEnabled).toBe(false);
    expect(collector.pendingCount).toBe(0);
    expect(collector.flush()).toBe(false);
  });

  it("batches and flushes samples via sendBeacon when maxBatchSize is reached", () => {
    const sendBeacon = vi.fn().mockReturnValue(true);
    Object.defineProperty(navigator, "sendBeacon", {
      value: sendBeacon,
      configurable: true,
    });

    const collector = new FrontendMetricsCollector({
      apiBaseUrl: "https://api.example.test",
      enabled: true,
      maxBatchSize: 2,
      getView: () => "globe",
    });

    collector.recordWebVital("LCP", 1842.34);
    expect(collector.pendingCount).toBe(1);
    expect(sendBeacon).not.toHaveBeenCalled();

    collector.recordGlobeFps(59.67);
    expect(collector.pendingCount).toBe(0);
    expect(sendBeacon).toHaveBeenCalledTimes(1);
    expect(sendBeacon.mock.calls[0]?.[0]).toBe(
      "https://api.example.test/api/v1/observability/rum",
    );
  });

  it("falls back to keepalive fetch when sendBeacon returns false", () => {
    Object.defineProperty(navigator, "sendBeacon", {
      value: vi.fn().mockReturnValue(false),
      configurable: true,
    });
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);

    const collector = new FrontendMetricsCollector({
      apiBaseUrl: "https://api.example.test",
      enabled: true,
      maxBatchSize: 10,
      getView: () => "statistics",
    });

    collector.recordCls(0.04123);
    collector.recordApiCall("/api/v1/statistics/bands", 142.8, "ok");
    collector.recordWebVital("INP", -5); // ignored invalid negative value
    expect(collector.pendingCount).toBe(2);

    expect(collector.flush()).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("https://api.example.test/api/v1/observability/rum");
    expect(init.keepalive).toBe(true);
    const body = JSON.parse(String(init.body)) as { samples: Array<Record<string, unknown>> };
    expect(body.samples).toEqual([
      { kind: "cls", view: "statistics", value: 0.0412 },
      {
        kind: "api_call",
        view: "statistics",
        endpoint_group: "statistics",
        outcome: "ok",
        value: 142.8,
      },
    ]);
  });

  it("attaches lifecycle listeners and cleans them up on stop", () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);
    Object.defineProperty(navigator, "sendBeacon", {
      value: undefined,
      configurable: true,
    });

    const collector = new FrontendMetricsCollector({
      apiBaseUrl: "https://api.example.test",
      enabled: true,
      getView: () => "globe",
    });

    const stop = collector.start();
    collector.recordWebVital("FCP", 420);
    window.dispatchEvent(new Event("pagehide"));
    expect(fetchMock).toHaveBeenCalledTimes(1);

    stop();
  });
});
