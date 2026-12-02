// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { GlobeAnomalyOverlay, OVERLAY_CHIP_LIMIT } from "./GlobeAnomalyOverlay";
import { anomalyFixture, stationAnomaly } from "./testFixtures";

afterEach(cleanup);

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
