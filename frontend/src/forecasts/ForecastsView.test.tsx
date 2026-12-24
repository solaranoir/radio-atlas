// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ForecastsView } from "./ForecastsView";
import { bandForecast, stationForecast, unavailableBand } from "./testFixtures";

const NOW = Date.parse("2026-12-02T10:30:00Z");
const DAY = [0.1, 0.2, 0.4, 0.6, 0.7, 0.8, 0.6, 0.3];

let requests: URL[] = [];
let failBands = false;

function respond(url: URL) {
    const endpoint = url.pathname.split("/").pop();
    if (endpoint === "bands") {
        if (failBands)
            return { ok: false, status: 503, json: async () => ({ error: { code: "forecast_unavailable", message: "x" } }) };
        const mode = url.searchParams.get("mode");
        const forecasts = [bandForecast("10m", DAY.map((p) => p / 2)), bandForecast("20m", DAY, { level: "medium" })];
        if (!mode)
            forecasts.push(bandForecast("20m", [0.1, 0.1], { mode: "CW", activity: false }));
        return { ok: true, json: async () => ({ forecasts, unavailable: [unavailableBand("160m")] }) };
    }
    const callsign = url.searchParams.get("callsign");
    if (callsign === "BAD!")
        return { ok: false, status: 422, json: async () => ({ error: { code: "invalid_callsign", message: "BAD! is not a callsign." } }) };
    if (callsign === "NOBODY")
        return { ok: true, json: async () => ({ forecasts: [], unavailable: [{ target: { kind: "station", label: "NOBODY as sender", band: null, mode: null, callsign, direction: "sender" }, reason: "no_history", message: "NOBODY wasn't heard in the last 30 days." }] }) };
    return { ok: true, json: async () => ({ forecasts: [stationForecast(callsign!, [0.9, 0.9])], unavailable: [] }) };
}

async function settle() {
    // jsdom fires hashchange in a later task; fetches resolve in microtasks.
    await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
        await Promise.resolve();
    });
}

async function navigate(hash: string) {
    await act(async () => {
        window.location.hash = hash;
        window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    await settle();
}

beforeEach(async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    requests = [];
    failBands = false;
    vi.stubGlobal("fetch", async (url: URL) => {
        requests.push(url);
        return respond(url);
    });
    window.location.hash = "#/forecasts";
});

afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    window.location.hash = "";
});

function grid() {
    return screen.getByRole("grid");
}

function rowLabels() {
    return within(grid()).getAllByRole("rowheader").map((cell) => cell.textContent);
}

it("shows every band by hour, in band order, with unavailable bands explained", async () => {
    render(<ForecastsView />);
    expect(screen.getByRole("status").textContent).toBe("Loading…");
    await settle();

    expect(rowLabels()).toEqual(["160m FT8", "20m FT8", "10m FT8"]);
    expect(within(grid()).getByText(/No forecast: No reports for 160m/)).toBeTruthy();
    expect(within(grid()).getAllByRole("gridcell", { name: /20m FT8, 14:00 UTC: 60% chance of opening, medium confidence/ })).toHaveLength(1);
    expect(within(grid()).getAllByText("Best 14–18 UTC")).toHaveLength(1);
    expect(within(grid()).getByText("Unlikely to open")).toBeTruthy();
    expect(screen.getByText(/Next 24 hours from 11:00 UTC · data through 10:00 UTC/)).toBeTruthy();
    expect(requests[0].searchParams.get("mode")).toBe("FT8");

    const activity = await screen.findByRole("region", { name: "Expected reports by band" });
    expect(within(activity).getByRole("list", { name: "Legend" }).textContent).toBe("20m10m");
});

it("details the first band, and another when selected by click or keyboard", async () => {
    render(<ForecastsView />);
    await settle();
    expect(screen.getByRole("heading", { level: 2, name: "20m FT8" })).toBeTruthy();
    expect(screen.getByText(/20m FT8 is open in an hour with at least 30,560 reports/)).toBeTruthy();
    expect(screen.getByText("Model seasonal_baseline 3 · issued 10:20 UTC")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "10m FT8" }));
    expect(screen.getByRole("heading", { level: 2, name: "10m FT8" })).toBeTruthy();

    const first = within(grid()).getAllByRole("gridcell", { name: /20m FT8, 11:00 UTC/ })[0];
    act(() => first.focus());
    expect(screen.getByRole("status").textContent).toContain("20m FT8, 11:00 UTC");
    fireEvent.keyDown(first, { key: "ArrowDown" });
    expect(document.activeElement?.getAttribute("aria-label")).toMatch(/^10m FT8, 11:00 UTC/);
    fireEvent.keyDown(document.activeElement!, { key: "End" });
    expect(document.activeElement?.getAttribute("aria-label")).toMatch(/^10m FT8, 18:00 UTC/);
    fireEvent.keyDown(document.activeElement!, { key: "ArrowUp" });
    fireEvent.keyDown(document.activeElement!, { key: "Enter" });
    expect(screen.getByRole("heading", { level: 2, name: "20m FT8" })).toBeTruthy();
});

it("keeps controls in the URL and asks the API again", async () => {
    render(<ForecastsView />);
    await settle();

    fireEvent.click(screen.getByRole("button", { name: "48h" }));
    await settle();
    expect(window.location.hash).toBe("#/forecasts?horizon=48");
    expect(requests.at(-1)?.searchParams.get("horizon_hours")).toBe("48");

    fireEvent.click(within(screen.getByRole("group", { name: "Forecast controls" })).getByRole("button", { name: "160m" }));
    await settle();
    expect(window.location.hash).toBe("#/forecasts?horizon=48&band=20m&band=10m");
    expect(rowLabels()).toEqual(["20m FT8", "10m FT8"]);

    fireEvent.change(screen.getByLabelText("Mode"), { target: { value: "all" } });
    await settle();
    expect(requests.at(-1)?.searchParams.has("mode")).toBe(false);
    expect(rowLabels()).toEqual(["20m CW", "20m FT8", "10m FT8"]);
});

it("follows Back to an earlier URL", async () => {
    render(<ForecastsView />);
    await settle();
    await navigate("#/forecasts?horizon=6");
    expect(requests.at(-1)?.searchParams.get("horizon_hours")).toBe("6");
    expect(screen.getByText(/Next 6 hours/)).toBeTruthy();
});

it("looks up a station, and explains an unknown or invalid one", async () => {
    render(<ForecastsView />);
    await settle();

    fireEvent.change(screen.getByLabelText("Station"), { target: { value: "k1abc" } });
    fireEvent.submit(screen.getByRole("search"));
    await settle();
    expect(window.location.hash).toBe("#/forecasts?callsign=K1ABC");
    expect(screen.getByRole("heading", { level: 2, name: "K1ABC as sender" })).toBeTruthy();
    expect(screen.getByText("K1ABC is on the air in an hour with at least 1 report as sender.")).toBeTruthy();

    await navigate("#/forecasts?callsign=NOBODY");
    expect(screen.getByText("No forecast for NOBODY as sender: NOBODY wasn't heard in the last 30 days.")).toBeTruthy();

    await navigate("#/forecasts?callsign=BAD!");
    expect(screen.getByRole("alert").textContent).toBe("BAD! is not a callsign.");
    expect(screen.getByLabelText("Station").getAttribute("aria-invalid")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await settle();
    expect(window.location.hash).toBe("#/forecasts");
});

it("says when forecasts couldn't load, and retries", async () => {
    failBands = true;
    render(<ForecastsView />);
    await settle();
    expect(screen.getByRole("alert").textContent).toBe("Forecasts couldn't be loaded (503).");

    failBands = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await settle();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(rowLabels()).toHaveLength(3);
});

it("marks data older than the next rollup as stale", async () => {
    vi.setSystemTime(Date.parse("2026-12-02T12:00:00Z"));
    render(<ForecastsView />);
    await settle();
    expect(screen.getByText("stale")).toBeTruthy();
});

it("offers every chart as a table", async () => {
    render(<ForecastsView />);
    await settle();
    const [overview] = screen.getAllByRole("button", { name: "Show table" });
    fireEvent.click(overview);
    const table = screen.getByRole("table", { name: "Best hours by band" });
    expect(within(table).getAllByRole("row").map((row) => row.textContent)).toContain("20m FT8Best 14–18 UTC20m FT8 is open in an hour with at least 30,560 reports (25% of its typical daily peak).");

    const activity = screen.getByRole("region", { name: "Expected reports by band" });
    fireEvent.click(within(activity).getByRole("button", { name: "Show table" }));
    expect(within(screen.getByRole("table", { name: "Expected reports per hour by band" })).getAllByRole("row")[1].textContent).toBe("11:00 UTC4,0002,000");

    const chance = screen.getByRole("region", { name: "Chance of opening, by hour" });
    fireEvent.click(within(chance).getByRole("button", { name: "Show table" }));
    const hours = screen.getByRole("table", { name: "20m FT8 forecast by hour" });
    expect(within(hours).getAllByRole("row")[4].textContent).toBe("14:00 UTC60%24,00018,000–31,200Medium confidenceNo data for the last 14 hours.");
});

it("says so when a model gives no reports estimate", async () => {
    window.location.hash = "#/forecasts?mode=all";
    render(<ForecastsView />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "20m CW" }));
    expect(screen.getByText("This model doesn't estimate reports, only the chance of opening.")).toBeTruthy();
    expect(screen.getByText("This forecast has no range.")).toBeTruthy();
});

it("says when nothing can be forecast yet", async () => {
    vi.stubGlobal("fetch", async () => ({ ok: true, json: async () => ({ forecasts: [], unavailable: [unavailableBand("20m")] }) }));
    render(<ForecastsView />);
    await settle();
    expect(screen.getByText(/No band can be forecast yet/)).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 2, name: /FT8$/ })).toBeNull();
});
