import { expect, it } from "vitest";
import { bestHours, formatPercent, hourRows, probabilityColor, probabilityStep, PROBABILITY_STEPS } from "./presentation";
import { forecastHour } from "./testFixtures";

it("puts each chance of opening in one of five steps", () => {
    expect([0, 0.19, 0.2, 0.5, 0.79, 0.8, 1].map(probabilityStep)).toEqual([0, 0, 1, 2, 3, 4, 4]);
    expect(probabilityColor(-1)).toBe(PROBABILITY_STEPS[0]);
    expect(probabilityColor(0.95)).toBe(PROBABILITY_STEPS[4]);
    expect(formatPercent(0.654)).toBe("65%");
});

it("names the longest run of likely hours", () => {
    const hours = [0.1, 0.6, 0.7, 0.2, 0.6, 0.8, 0.9, 0.3].map((p, index) => forecastHour(index, p));
    // Hours start at 11:00 UTC: the run is hours 4–6, 15:00 to 18:00.
    expect(bestHours(hours)).toBe("Best 15–18 UTC");
});

it("handles a run that reaches the last hour, low confidence and no opening", () => {
    expect(bestHours([0.1, 0.6, 0.7].map((p, index) => forecastHour(index, p)))).toBe("Best 12–14 UTC");
    expect(bestHours([0.6, 0.7].map((p, index) => forecastHour(index, p, "low")))).toBe("Likely 11–13 UTC");
    expect(bestHours([0.1, 0.4].map((p, index) => forecastHour(index, p)))).toBe("Unlikely to open");
});

it("explains an hour in the tooltip, including one with no range", () => {
    expect(hourRows(forecastHour(0, 0.5, "medium")).map((row) => row.value)).toEqual(["50%", "20,000", "15,000–26,000", "Medium confidence"]);
    expect(hourRows(forecastHour(0, 0.5, "medium")).at(-1)?.label).toBe("No data for the last 14 hours.");
    expect(hourRows(forecastHour(0, 0.5, "high", false)).map((row) => row.value)).toEqual(["50%", "No range", "Low confidence"]);
});
