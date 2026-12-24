/**
 * W3C Trace Context (traceparent) helper for browser-to-API correlation
 * (Phase 5 Story 2.3).
 */

function randomHex(byteLength: number): string {
  const bytes = new Uint8Array(byteLength);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < byteLength; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  // W3C Trace Context forbids all-zero trace-id and parent-id.
  if (bytes.every((b) => b === 0)) {
    bytes[byteLength - 1] = 1;
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function createTraceparent(sampled = true): string {
  const traceId = randomHex(16);
  const spanId = randomHex(8);
  const flags = sampled ? "01" : "00";
  return `00-${traceId}-${spanId}-${flags}`;
}

export function withTraceHeaders(
  headers: Record<string, string> = {},
): Record<string, string> {
  if ("traceparent" in headers || "Traceparent" in headers) {
    return { ...headers };
  }
  return {
    ...headers,
    traceparent: createTraceparent(true),
  };
}
