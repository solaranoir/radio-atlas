// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { NextHoursCard } from "./NextHoursCard";
import { bandForecast, unavailableBand } from "./testFixtures";

let requests: URL[] = [];

async function settle() {
    await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
    });
}

beforeEach(() => {
    requests = [];
    vi.stubGlobal("fetch", async (url: URL) => {
        requests.push(url);
        return { ok: true, json: async () => ({ forecasts: [bandForecast("20m", [0.2, 0.6, 0.7, 0.1])], unavailable: [unavailableBand("10m")] }) };
    });
});

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

it("lists each band's best hours when no band is chosen", async () => {
    render(<NextHoursCard band={null} mode={null} />);
    expect(screen.getByRole("status").textContent).toBe("Loading forecasts…");
    await settle();
    expect(requests[0].searchParams.get("horizon_hours")).toBe("12");
    expect(requests[0].searchParams.get("mode")).toBe("FT8");
    expect(screen.getByText("20m FT8").nextSibling?.textContent).toBe("Best 12–14 UTC");
    expect(screen.getByText("10m FT8").nextSibling?.textContent).toBe("No forecast");
    expect(screen.getByRole("link", { name: "All forecasts" }).getAttribute("href")).toBe("#/forecasts?horizon=12");
});

it("shows the chosen band's hours, or why there are none", async () => {
    const { rerender } = render(<NextHoursCard band="20m" mode="FT8" />);
    await settle();
    expect(screen.getByText("20m FT8: Best 12–14 UTC")).toBeTruthy();
    expect(screen.getByRole("list", { name: "20m FT8, chance of opening by hour" }).children).toHaveLength(4);
    expect(screen.getByLabelText("12:00 UTC: 60%")).toBeTruthy();
    expect(screen.getByRole("link", { name: "All forecasts" }).getAttribute("href")).toBe("#/forecasts?horizon=12&band=20m");

    rerender(<NextHoursCard band="10m" mode="FT8" />);
    expect(screen.getByText(/10m FT8: No reports for 10m/)).toBeTruthy();
    rerender(<NextHoursCard band="40m" mode="FT8" />);
    expect(screen.getByText("No forecast for 40m yet.")).toBeTruthy();
});

it("says when forecasts couldn't load", async () => {
    vi.stubGlobal("fetch", async () => ({ ok: false, status: 503, json: async () => ({}) }));
    render(<NextHoursCard band={null} mode="CW" />);
    await settle();
    expect(screen.getByRole("alert").textContent).toBe("Forecasts couldn't be loaded (503).");
});
