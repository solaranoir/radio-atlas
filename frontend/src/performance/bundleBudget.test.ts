import { describe, expect, it } from "vitest";
import perfBudgets from "../../perf-budgets.json";
import { evaluatePerformanceBudget } from "./profiler";

describe("bundle size budgets (Story 6.2)", () => {
    it("defines tight, positive production budgets in perf-budgets.json", () => {
        expect(perfBudgets.maxEntryJsGzipKb).toBeGreaterThan(0);
        expect(perfBudgets.maxEntryJsGzipKb).toBeLessThanOrEqual(50);
        expect(perfBudgets.maxTotalJsGzipKb).toBeLessThanOrEqual(250);
        expect(perfBudgets.maxThreeVendorGzipKb).toBeLessThanOrEqual(150);
        expect(perfBudgets.maxReactVendorGzipKb).toBeLessThanOrEqual(70);
        expect(perfBudgets.maxCssGzipKb).toBeLessThanOrEqual(10);
        expect(perfBudgets.maxEarthTextureRawKb).toBeLessThanOrEqual(300);
        expect(perfBudgets.maxTotalDistRawKb).toBeLessThanOrEqual(1350);
        expect(perfBudgets.maxTotalDistGzipKb).toBeLessThanOrEqual(500);
    });

    it("evaluates measured bundle outputs against perf-budgets.json", () => {
        const passing = evaluatePerformanceBudget([
            {
                metric: "entry_js_gzip_kb",
                actual: 40.08,
                budget: perfBudgets.maxEntryJsGzipKb,
                unit: "kB",
            },
            {
                metric: "earth_texture_raw_kb",
                actual: 198.56,
                budget: perfBudgets.maxEarthTextureRawKb,
                unit: "kB",
            },
            {
                metric: "total_dist_gzip_kb",
                actual: 429.86,
                budget: perfBudgets.maxTotalDistGzipKb,
                unit: "kB",
            },
        ]);
        expect(passing.passed).toBe(true);

        const failing = evaluatePerformanceBudget([
            {
                metric: "earth_texture_raw_kb",
                actual: 1578.37,
                budget: perfBudgets.maxEarthTextureRawKb,
                unit: "kB",
            },
        ]);
        expect(failing.passed).toBe(false);
        expect(failing.checks[0].passed).toBe(false);
    });
});
