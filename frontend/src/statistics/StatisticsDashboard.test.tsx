// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { bandRow, solarFixture, stationRow } from "./testFixtures";
import { StatisticsDashboard } from "./StatisticsDashboard";

const NOW = Date.parse("2026-12-02T15:20:00Z");
const h = (hour: number) => `2026-12-02T${String(hour).padStart(2, "0")}:00:00Z`;

let requests: URL[] = [];
let failBands = false;

function respond(url: URL) {
    const endpoint = url.pathname.split("/").pop();
    if (endpoint === "bands") {
        if (failBands)
            return { ok: false, status: 502, json: async () => ({}) };
        const band = url.searchParams.get("band");
        const rows = [bandRow(h(12), "20m", 40, { snr: -10 }), bandRow(h(12), "10m", 10, { snr: -4 }), bandRow(h(14), "20m", 20, { snr: -6 })];
        return { ok: true, json: async () => rows.filter((row) => !band || row.band === band) };
    }
    if (endpoint === "stations") {
        const callsign = url.searchParams.get("callsign");
        const rows = callsign === "NOBODY" ? [] : callsign ? [stationRow(callsign, 2, 1)] : [stationRow("K1ABC", 30, 12), stationRow("W2XYZ", 4, 20)];
        return { ok: true, json: async () => rows };
    }
    return {
        ok: true,
        json: async () => solarFixture([
            { bucket_start: h(12), solar_value: 2.33, observation_count: 50, average_snr_db: -8.8 },
            { bucket_start: h(13), solar_value: 3, observation_count: 30, average_snr_db: null },
            { bucket_start: h(14), solar_value: 4.67, observation_count: 20, average_snr_db: -6 },
        ], -0.97),
    };
}

beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    requests = [];
    failBands = false;
    vi.stubGlobal("fetch", async (url: URL) => {
        requests.push(url);
        return respond(url);
    });
});

afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

async function renderDashboard() {
    render(<StatisticsDashboard />);
    await act(async () => { });
}

const card = (name: string | RegExp) => screen.getByRole("region", { name });
const latest = (endpoint: string) => [...requests].reverse().find((url) => url.pathname.endsWith(endpoint))!;

it("shows computed statistics for the last 24 hours", async () => {
    await renderDashboard();

    expect(screen.getByRole("heading", { level: 1, name: "Statistics" })).toBeTruthy();
    expect(screen.getByText("Hourly buckets, Dec 1, 16:00 UTC to Dec 2, 15:00 UTC")).toBeTruthy();
    expect(Object.fromEntries(latest("bands").searchParams)).toEqual({
        start_time: "2026-12-01T16:00:00Z",
        end_time: "2026-12-02T16:00:00Z",
        resolution: "hour",
    });

    const tiles = screen.getAllByRole("definition").map((node) => node.textContent);
    expect(tiles).toEqual(expect.arrayContaining(["70", "20m", "r -0.97", "3 paired buckets", "-8.0 dB"]));

    expect(within(card("Band activity over time")).getByRole("img", { name: /Observations per hour by band/ })).toBeTruthy();
    expect(within(card("Band activity over time")).getByRole("list", { name: "Legend" }).textContent).toBe("20m10m");
    expect(within(card("Busiest bands")).getByRole("img", { name: "20m: 60" })).toBeTruthy();
    expect(within(card("Top 15 stations")).getByRole("img", { name: "K1ABC: 42 (Sent 30, Received 12)" })).toBeTruthy();
    expect(card("Does Kp index track radio activity?").textContent).toContain("Activity: Strong negative relationship (r = -0.97, 3 buckets).");
    expect(within(card("Kp index and radio activity")).getAllByRole("img")).toHaveLength(2);
});

it("offers every chart as a table", async () => {
    await renderDashboard();

    fireEvent.click(within(card("Band activity over time")).getByRole("button", { name: "Show table" }));
    const table = within(card("Band activity over time")).getByRole("table");
    const rows = within(table).getAllByRole("row").map((row) => row.textContent);
    // A header, then one row per hour; the 13:00 bucket had no reports at all.
    expect(rows).toHaveLength(25);
    expect(rows).toContain("Dec 2, 12:00 UTC4010");
    expect(rows).toContain("Dec 2, 13:00 UTC——");
    expect(rows).toContain("Dec 2, 14:00 UTC200");

    fireEvent.click(within(card("Busiest bands")).getByRole("button", { name: "Show table" }));
    expect(within(card("Busiest bands")).getAllByRole("row").map((row) => row.textContent)).toEqual([
        "BandObservationsShareAverage SNR",
        "20m6086%-8.7 dB",
        "10m1014%-4.0 dB",
    ]);

    fireEvent.click(within(card("Top 15 stations")).getByRole("button", { name: "Show table" }));
    expect(within(card("Top 15 stations")).getAllByRole("row").map((row) => row.textContent)).toEqual([
        "CallsignSentReceivedTotalAverage SNR",
        "K1ABC301242No SNR",
        "W2XYZ42024No SNR",
    ]);

    fireEvent.click(within(card("Kp index and radio activity")).getByRole("button", { name: "Show table" }));
    expect(within(card("Kp index and radio activity")).getAllByRole("row")[2].textContent).toBe("Dec 2, 13:00 UTC330No SNR");
});

it("scopes every chart to the band and range filters", async () => {
    await renderDashboard();
    const stationRequests = requests.filter((url) => url.pathname.endsWith("stations")).length;

    fireEvent.change(screen.getByLabelText("Band"), { target: { value: "10m" } });
    await act(async () => { });
    expect(latest("bands").searchParams.get("band")).toBe("10m");
    expect(latest("solar-correlation").searchParams.get("band")).toBe("10m");
    // Station totals are not split by band, so they are not refetched.
    expect(requests.filter((url) => url.pathname.endsWith("stations"))).toHaveLength(stationRequests);
    expect(within(card("Busiest bands")).queryByRole("img", { name: /20m/ })).toBeNull();

    fireEvent.change(screen.getByLabelText("Mode"), { target: { value: "CW" } });
    fireEvent.change(screen.getByLabelText("Time range"), { target: { value: "30d" } });
    await act(async () => { });
    expect(Object.fromEntries(latest("bands").searchParams)).toMatchObject({
        resolution: "day",
        start_time: "2026-11-03T00:00:00Z",
        end_time: "2026-12-03T00:00:00Z",
        mode: "CW",
    });

    fireEvent.change(screen.getByLabelText("Ending (UTC day)"), { target: { value: "2026-11-15" } });
    await act(async () => { });
    expect(latest("stations").searchParams.get("end_time")).toBe("2026-11-16T00:00:00Z");

    fireEvent.change(screen.getByLabelText("Solar measure"), { target: { value: "solar_flux" } });
    await act(async () => { });
    expect(latest("solar-correlation").searchParams.get("observation_type")).toBe("solar_flux");
    expect(card("Does Solar flux (10.7 cm) track radio activity?")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Ending (UTC day)"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Band"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Mode"), { target: { value: "" } });
    await act(async () => { });
    expect(latest("bands").searchParams.has("band")).toBe(false);
    expect(latest("bands").searchParams.has("mode")).toBe(false);
});

it("looks up one station and clears back to the busiest", async () => {
    await renderDashboard();

    fireEvent.change(screen.getByLabelText("Station"), { target: { value: " kk7qea " } });
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    await act(async () => { });
    expect(latest("stations").searchParams.get("callsign")).toBe("KK7QEA");
    expect((screen.getByLabelText("Station") as HTMLInputElement).value).toBe("KK7QEA");
    expect(within(card("Station KK7QEA")).getByRole("img", { name: /KK7QEA: 3/ })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Station"), { target: { value: "nobody" } });
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    await act(async () => { });
    expect(card("Station NOBODY").textContent).toContain("NOBODY has no reports in this range.");

    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await act(async () => { });
    expect(latest("stations").searchParams.get("limit")).toBe("15");
    expect(card("Top 15 stations")).toBeTruthy();
});

it("refreshes to the current hour and reports a failed section", async () => {
    await renderDashboard();
    failBands = true;
    vi.setSystemTime(Date.parse("2026-12-02T17:05:00Z"));

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await act(async () => { });

    expect(latest("bands").searchParams.get("end_time")).toBe("2026-12-02T18:00:00Z");
    expect(within(card("Band activity over time")).getByRole("alert").textContent).toBe("Band statistics could not load (502).");
    // The previous chart stays under the error.
    expect(within(card("Band activity over time")).getByRole("img", { name: /Observations per hour/ })).toBeTruthy();
});

it("says so when a range has no data", async () => {
    vi.stubGlobal("fetch", async (url: URL) => ({
        ok: true,
        json: async () => url.pathname.endsWith("solar-correlation") ? solarFixture() : [],
    }));
    await renderDashboard();

    expect(card("Band activity over time").textContent).toContain("No band activity in this range (all bands, all modes).");
    expect(card("Top 15 stations").textContent).toContain("No station activity in this range.");
    expect(card("Kp index and radio activity").textContent).toContain("No buckets in this range have both Kp index readings and radio activity");
    expect(screen.getAllByRole("definition").map((node) => node.textContent)).toContain("—");
});

it("shows loading placeholders until the first answers arrive", async () => {
    let release!: () => void;
    const gate = new Promise<void>((done) => { release = done; });
    vi.stubGlobal("fetch", async (url: URL) => {
        await gate;
        return respond(url);
    });
    await renderDashboard();

    expect(screen.getAllByRole("definition").filter((node) => node.classList.contains("stat-tile__value")).map((node) => node.textContent))
        .toEqual(["—", "—", "—", "—"]);
    expect(document.querySelector(".stat-tiles")?.getAttribute("aria-busy")).toBe("true");
    for (const name of ["Band activity over time", "Busiest bands", "Top 15 stations", "Kp index and radio activity"])
        expect(within(card(name)).getByRole("status").textContent).toContain("Loading…");

    await act(async () => { release(); });

    expect(document.querySelector(".stat-tiles")?.getAttribute("aria-busy")).toBe("false");
    expect(within(card("Busiest bands")).getByRole("img", { name: "20m: 60" })).toBeTruthy();
});

it("keeps the previous charts visible while a slow filter change loads", async () => {
    await renderDashboard();
    let release!: () => void;
    const gate = new Promise<void>((done) => { release = done; });
    vi.stubGlobal("fetch", async (url: URL) => {
        requests.push(url);
        await gate;
        return respond(url);
    });

    fireEvent.change(screen.getByLabelText("Band"), { target: { value: "10m" } });
    await act(async () => { });

    // The old 20m bar stays, dimmed and marked busy, instead of a blank card.
    const busiest = card("Busiest bands");
    expect(busiest.getAttribute("aria-busy")).toBe("true");
    expect(within(busiest).getByRole("img", { name: "20m: 60" })).toBeTruthy();
    expect(busiest.querySelector(".is-reloading")).not.toBeNull();
    // The filters stay usable while the request is pending.
    expect((screen.getByLabelText("Band") as HTMLSelectElement).disabled).toBe(false);

    await act(async () => { release(); });

    expect(busiest.getAttribute("aria-busy")).toBe("false");
    expect(within(busiest).queryByRole("img", { name: /20m/ })).toBeNull();
    expect(within(busiest).getByRole("img", { name: "10m: 10" })).toBeTruthy();
});

it("reports station and solar failures in their own cards", async () => {
    vi.stubGlobal("fetch", async (url: URL) => url.pathname.endsWith("bands")
        ? respond(url)
        : { ok: false, status: 503, json: async () => ({}) });
    await renderDashboard();

    expect(within(card("Top 15 stations")).getByRole("alert").textContent).toBe("Station statistics could not load (503).");
    expect(within(card("Kp index and radio activity")).getByRole("alert").textContent).toBe("Solar correlation could not load (503).");
    // Band charts are unaffected.
    expect(within(card("Busiest bands")).queryByRole("alert")).toBeNull();
    expect(within(card("Busiest bands")).getByRole("img", { name: "20m: 60" })).toBeTruthy();
});

it("lets the end day go no later than today in UTC", async () => {
    await renderDashboard();

    expect(screen.getByLabelText("Ending (UTC day)").getAttribute("max")).toBe("2026-12-02");

    fireEvent.change(screen.getByLabelText("Time range"), { target: { value: "7d" } });
    await act(async () => { });
    expect(Object.fromEntries(latest("bands").searchParams)).toMatchObject({
        resolution: "hour",
        start_time: "2026-11-25T16:00:00Z",
        end_time: "2026-12-02T16:00:00Z",
    });
});
