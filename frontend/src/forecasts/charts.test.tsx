// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { ProbabilityColumns } from "./ProbabilityColumns";
import { ReportsChart } from "./ReportsChart";
import { forecastHour } from "./testFixtures";

afterEach(cleanup);

const hours = [0.2, 0.6, 0.9, 0].map((p, index) => forecastHour(index, p, index === 1 ? "medium" : index === 2 ? "low" : "high"));

it("draws a column per likely hour on a fixed axis, with confidence lines", () => {
    const { container } = render(<ProbabilityColumns label="20m" hours={hours} color="#338ced" />);
    expect(container.querySelectorAll("path")).toHaveLength(3);
    expect([...container.querySelectorAll(".chart__tick")].map((tick) => tick.textContent)).toEqual(["0%", "50%", "100%", "11", "14"]);
    expect(container.querySelectorAll(".confidence-strip--high")).toHaveLength(2);
    expect(container.querySelectorAll(".confidence-strip--medium")).toHaveLength(1);
});

it("reads each hour from the keyboard", () => {
    render(<ProbabilityColumns label="20m" hours={hours} color="#338ced" />);
    const chart = screen.getByRole("img");
    fireEvent.keyDown(chart, { key: "ArrowRight" });
    expect(screen.getByRole("status").textContent).toContain("11:00 UTC");
    fireEvent.keyDown(chart, { key: "End" });
    expect(screen.getByRole("status").textContent).toContain("14:00 UTC");
    fireEvent.keyDown(chart, { key: "Escape" });
    fireEvent.blur(chart);
    expect(screen.queryByRole("status")).toBeNull();
});

it("draws expected reports with the range and the open threshold, gaps where there's no range", () => {
    const gappy = [forecastHour(0, 0.5), forecastHour(1, 0.5, "low", false), forecastHour(2, 0.8), forecastHour(3, 0.9)];
    const { container } = render(<ReportsChart label="20m" hours={gappy} color="#338ced" threshold={30_000} />);
    expect(container.querySelectorAll(".forecast-range")).toHaveLength(2);
    expect(container.querySelectorAll("polyline")).toHaveLength(1);
    expect(container.querySelectorAll("circle")).toHaveLength(1);
    expect(screen.getByText("open")).toBeTruthy();

    const chart = screen.getByRole("img");
    fireEvent.keyDown(chart, { key: "Home" });
    expect(screen.getByRole("status").textContent).toContain("reports expected");
    fireEvent.keyDown(chart, { key: "ArrowRight" });
    expect(screen.getByRole("status").textContent).toContain("too little history for a range");
});

it("follows the pointer to the nearest hour", () => {
    render(<ReportsChart label="20m" hours={hours} color="#338ced" threshold={null} />);
    const chart = screen.getByRole("img");
    fireEvent.pointerMove(chart, { clientX: 10_000 });
    expect(screen.getByRole("status").textContent).toContain("14:00 UTC");
    fireEvent.pointerLeave(chart);
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText("open")).toBeNull();
});
