import { describe, expect, it } from "vitest";
import { createTraceparent, withTraceHeaders } from "./tracing";

const TRACEPARENT_RE = /^00-[0-9a-f]{32}-[0-9a-f]{16}-(00|01)$/;

describe("W3C traceparent helpers", () => {
  it("generates valid non-zero sampled and unsampled traceparent headers", () => {
    const sampled = createTraceparent(true);
    const unsampled = createTraceparent(false);

    expect(sampled).toMatch(TRACEPARENT_RE);
    expect(sampled.endsWith("-01")).toBe(true);
    expect(unsampled).toMatch(TRACEPARENT_RE);
    expect(unsampled.endsWith("-00")).toBe(true);
    expect(sampled.split("-")[1]).not.toBe("0".repeat(32));
    expect(sampled.split("-")[2]).not.toBe("0".repeat(16));
  });

  it("injects traceparent without overwriting an existing traceparent header", () => {
    const injected = withTraceHeaders({ "Content-Type": "application/json" });
    expect(injected["Content-Type"]).toBe("application/json");
    expect(injected.traceparent).toMatch(TRACEPARENT_RE);

    const existing = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
    const preserved = withTraceHeaders({ traceparent: existing });
    expect(preserved.traceparent).toBe(existing);
  });
});
