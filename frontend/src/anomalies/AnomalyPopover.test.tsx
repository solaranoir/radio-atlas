// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AnomalyPopover, POPOVER_LIMIT } from "./AnomalyPopover";
import { anomalyFixture, stationAnomaly } from "./testFixtures";

afterEach(cleanup);

it("explains each event and takes focus", () => {
    const onReplay = vi.fn();
    render(<AnomalyPopover anomalies={[anomalyFixture(), { ...stationAnomaly("s", "K1ABC"), robust_z: null, evidence: {}, source_observations: { ...anomalyFixture().source_observations, retained: false } }]} heading="2 anomalies" onClose={vi.fn()} onReplay={onReplay} anchor={0.25} />);

    const dialog = screen.getByRole("dialog", { name: "2 anomalies" });
    expect(document.activeElement).toBe(dialog);
    expect(dialog.style.left).toBe("25%");
    expect(screen.getByText("10m FT8")).toBeTruthy();
    expect(screen.getByText(/2,410 against an expected 380/)).toBeTruthy();
    expect(screen.getByText("5.8")).toBeTruthy();
    expect(screen.getAllByText("Robust z")).toHaveLength(1);
    expect(screen.getByText(/have aged out/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Replay from this time" }));
    expect(onReplay).toHaveBeenCalled();
});

it("closes on Escape or Close and counts events beyond the limit", () => {
    const onClose = vi.fn();
    const many = Array.from({ length: POPOVER_LIMIT + 3 }, (_, i) => anomalyFixture({ id: `a${i}` }));
    render(<AnomalyPopover anomalies={many} heading="Many" onClose={onClose} />);

    expect(screen.getAllByRole("listitem")).toHaveLength(POPOVER_LIMIT);
    expect(screen.getByText("3 more not shown.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Replay from this time" })).toBeNull();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(2);
});
