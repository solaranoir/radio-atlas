import { expect, it } from "vitest";
import { bandSeries, bandsIn, gridRows } from "./rows";
import { bandForecast, unavailableBand } from "./testFixtures";

const data = {
    forecasts: [bandForecast("10m", [0.9]), bandForecast("20m", [0.2]), bandForecast("20m", [0.4], { mode: "CW" })],
    unavailable: [unavailableBand("160m"), unavailableBand("6m")],
};

it("orders rows by band, longest wavelength first, never by probability", () => {
    expect(gridRows(data, []).map((row) => row.label)).toEqual(["160m FT8", "20m CW", "20m FT8", "10m FT8", "6m FT8"]);
    expect(gridRows(data, [])[0]).toMatchObject({ hours: null, message: expect.stringContaining("No reports") });
});

it("shows only the chosen bands", () => {
    expect(gridRows(data, ["10m", "160m"]).map((row) => row.label)).toEqual(["160m FT8", "10m FT8"]);
    expect(bandsIn(data)).toEqual(["160m", "20m", "10m", "6m"]);
    expect(bandsIn(null)).toEqual([]);
});

it("adds each band's expected reports across modes, in band order, with gaps", () => {
    const { times, series } = bandSeries([
        bandForecast("10m", [0.5, 0.5]),
        bandForecast("20m", [0.5, 1]),
        bandForecast("20m", [0.5, 0.5], { mode: "CW" }),
        bandForecast("15m", [0.5], { activity: false }),
    ]);
    expect(times).toHaveLength(2);
    expect(series).toEqual([
        { key: "20m", label: "20m", values: [40_000, 60_000] },
        { key: "10m", label: "10m", values: [20_000, 20_000] },
    ]);
    expect(gridRows(data, [])[1].color).toBe("#338ced");
    expect(gridRows(data, [])[0].color).toBe("#8b98a9");
});
