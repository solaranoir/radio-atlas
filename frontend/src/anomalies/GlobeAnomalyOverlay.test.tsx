// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { result } from "../stories/testFixtures";
import { GlobeAnomalyOverlay, OVERLAY_CHIP_LIMIT } from "./GlobeAnomalyOverlay";
import { anomalyFixture, stationAnomaly } from "./testFixtures";

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

it("renders nothing when there is nothing to report", () => {
    const { container } = render(<GlobeAnomalyOverlay anomalies={[]} heading="Anomalies" error={null} unplaced={0} />);

    expect(container.innerHTML).toBe("");
});

it("lists events as chips that open details and return focus", () => {
    render(<GlobeAnomalyOverlay anomalies={[anomalyFixture(), stationAnomaly("s", "K1ABC")]} heading="Anomalies at Jan 1, 05:30 UTC" error={null} unplaced={1} />);

    expect(screen.getByRole("region", { name: "Anomalies on the globe" })).toBeTruthy();
    expect(screen.getByText("2 anomalies · 1 without a known location")).toBeTruthy();
    const chip = screen.getByRole("button", { name: /Major\s+10m FT8/ });
    fireEvent.click(chip);
    expect(screen.getByRole("dialog", { name: "Major anomaly" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(chip);
});

it("folds extra events into a list and shows load errors", () => {
    const many = Array.from({ length: OVERLAY_CHIP_LIMIT + 2 }, (_, i) => anomalyFixture({ id: `a${i}` }));
    render(<GlobeAnomalyOverlay anomalies={many} heading="Anomalies" error="Anomalies could not load (503)." unplaced={0} />);

    expect(screen.getByRole("alert").textContent).toContain("503");
    fireEvent.click(screen.getByRole("button", { name: "2 more" }));
    expect(screen.getByRole("dialog", { name: "7 anomalies" })).toBeTruthy();
});

it("explains an event in a story panel and returns focus to its chip", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", async (_url: URL, init: RequestInit) => {
        requests.push(String(init.body));
        return { ok: true, status: 200, json: async () => result() };
    });
    render(<GlobeAnomalyOverlay anomalies={[anomalyFixture({ id: "a1" })]} heading="Anomalies" error={null} unplaced={0} />);
    const chip = screen.getByRole("button", { name: /Major\s+10m FT8/ });
    fireEvent.click(chip);
    fireEvent.click(screen.getByRole("button", { name: "Explain this: 10m FT8" }));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

    expect(screen.queryByRole("dialog", { name: "Major anomaly" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Story: 10m FT8" })).toBeTruthy();
    expect(JSON.parse(requests[0])).toEqual({ anomaly_id: "a1", regenerate: false });
    expect(screen.getByRole("heading", { name: "A geomagnetic storm reshaped 20m FT8 activity" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(chip);
});
