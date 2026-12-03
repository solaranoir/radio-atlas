import { expect, it } from "vitest";
import { describeCorrelation, formatCorrelation } from "./correlation";
import { bandColor, OTHER_COLOR, SERIES_COLORS } from "./palette";

it("describes r with direction and strength", () => {
    expect(describeCorrelation({ correlation: 0.72, sample_count: 24 })).toBe("Strong positive relationship (r = 0.72, 24 buckets).");
    expect(describeCorrelation({ correlation: -0.4, sample_count: 24 })).toBe("Moderate negative relationship (r = -0.40, 24 buckets).");
    expect(describeCorrelation({ correlation: 0.2, sample_count: 24 })).toBe("Weak positive relationship (r = 0.20, 24 buckets).");
    expect(describeCorrelation({ correlation: 0.05, sample_count: 24 })).toBe("No clear linear relationship (r = 0.05, 24 buckets).");
});

it("refuses to read r from too few buckets", () => {
    expect(describeCorrelation({ correlation: 1, sample_count: 2 })).toBe("Not enough paired buckets (2) to estimate a correlation.");
    expect(describeCorrelation({ correlation: null, sample_count: 0 })).toContain("Not enough");
    expect(formatCorrelation({ correlation: 1, sample_count: 2 })).toBe("—");
    expect(formatCorrelation({ correlation: -0.456, sample_count: 10 })).toBe("-0.46");
});

it("keeps each band's color fixed and folds others into one", () => {
    expect(bandColor("20m")).toBe(SERIES_COLORS[0]);
    expect(bandColor("10m")).toBe(SERIES_COLORS[4]);
    expect(bandColor("40m")).toBe(OTHER_COLOR);
});
