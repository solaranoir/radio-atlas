import type { Correlation } from "../api/statistics";

/** Fewer paired buckets than this and r says little; the API returns null below 2. */
export const MIN_CORRELATION_SAMPLES = 3;

/** Pearson r in words: direction plus a conventional strength band. */
export function describeCorrelation({ correlation, sample_count }: Correlation): string {
    if (correlation === null || sample_count < MIN_CORRELATION_SAMPLES)
        return `Not enough paired buckets (${sample_count}) to estimate a correlation.`;
    const strength = Math.abs(correlation);
    if (strength < 0.1)
        return `No clear linear relationship (r = ${correlation.toFixed(2)}, ${sample_count} buckets).`;
    const band = strength < 0.3 ? "Weak" : strength < 0.6 ? "Moderate" : "Strong";
    const direction = correlation > 0 ? "positive" : "negative";
    return `${band} ${direction} relationship (r = ${correlation.toFixed(2)}, ${sample_count} buckets).`;
}

export function formatCorrelation({ correlation, sample_count }: Correlation): string {
    return correlation === null || sample_count < MIN_CORRELATION_SAMPLES ? "—" : correlation.toFixed(2);
}
