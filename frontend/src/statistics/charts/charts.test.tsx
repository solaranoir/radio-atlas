// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BarChart } from "./BarChart";
import { ChartCard, DataTable } from "./ChartCard";
import { LineChart } from "./LineChart";
import { ScatterChart } from "./ScatterChart";

afterEach(cleanup);

const hour = 3_600_000;
const times = [0, hour, 2 * hour].map((offset) => Date.parse("2026-12-01T00:00:00Z") + offset);

function lineChart() {
    return render(
        <LineChart
            label="Observations per hour by band"
            times={times}
            series={[
                { key: "20m", label: "20m", color: "#338ced", values: [5, null, 7] },
                { key: "10m", label: "10m", color: "#e24d8b", values: [1, null, 2] },
            ]}
            formatTime={(time) => new Date(time).toISOString()}
            formatValue={String}
        />,
    );
}

it("steps a line chart's crosshair with the keyboard and lists every series", () => {
    lineChart();
    const plot = screen.getByRole("img", { name: /Observations per hour by band/ });
    expect(screen.queryByRole("status")).toBeNull();

    fireEvent.keyDown(plot, { key: "ArrowRight" });
    expect(screen.getByRole("status").textContent).toContain("2026-12-01T00:00:00.000Z");
    expect(screen.getByRole("status").textContent).toContain("520m");

    fireEvent.keyDown(plot, { key: "ArrowRight" });
    expect(screen.getByRole("status").textContent).toContain("No data20m");

    fireEvent.keyDown(plot, { key: "End" });
    expect(screen.getByRole("status").textContent).toContain("720m");
    fireEvent.keyDown(plot, { key: "Home" });
    expect(screen.getByRole("status").textContent).toContain("00:00:00");
    fireEvent.keyDown(plot, { key: "ArrowLeft" });
    fireEvent.keyDown(plot, { key: "a" });
    expect(screen.getByRole("status").textContent).toContain("00:00:00");

    fireEvent.blur(plot);
    expect(screen.queryByRole("status")).toBeNull();
});

it("splits a line at gaps and snaps the pointer to the nearest bucket", () => {
    const { container } = lineChart();
    // Both series break at the null: two single-point runs each, drawn as dots.
    expect(container.querySelectorAll("polyline")).toHaveLength(0);
    expect(container.querySelectorAll("circle")).toHaveLength(4);

    const plot = screen.getByRole("img", { name: /Observations/ });
    // jsdom has no layout: the plot starts at x = 0, 640px wide by default.
    fireEvent.pointerMove(plot, { clientX: 620 });
    expect(screen.getByRole("status").textContent).toContain("02:00:00");
    fireEvent.pointerLeave(plot);
    expect(screen.queryByRole("status")).toBeNull();
});

it("draws a continuous run as one line", () => {
    const { container } = render(
        <LineChart label="Kp" times={times} series={[{ key: "kp", label: "Kp", color: "#d28e05", values: [1, 2, 3] }]} formatTime={String} formatValue={String} zeroBased={false} />,
    );
    expect(container.querySelectorAll("polyline")).toHaveLength(1);
});

it("labels each bar and shows its tooltip on focus", () => {
    render(
        <BarChart
            label="Stations"
            formatValue={String}
            rows={[
                { key: "K1ABC", label: "K1ABC", segments: [
                    { key: "sent", label: "Sent", value: 6, color: "#338ced" },
                    { key: "received", label: "Received", value: 4, color: "#e76624" },
                ], details: [{ key: "snr", label: "Average SNR", value: "-8.0 dB" }] },
                { key: "W2XYZ", label: "W2XYZ", segments: [
                    { key: "sent", label: "Sent", value: 0, color: "#338ced" },
                    { key: "received", label: "Received", value: 3, color: "#e76624" },
                ] },
            ]}
        />,
    );

    const bar = screen.getByRole("img", { name: "K1ABC: 10 (Sent 6, Received 4)" });
    fireEvent.focus(bar);
    expect(screen.getByRole("status").textContent).toContain("K1ABC6Sent4Received-8.0 dBAverage SNR");
    fireEvent.blur(bar);
    expect(screen.queryByRole("status")).toBeNull();

    const other = screen.getByRole("img", { name: /W2XYZ: 3/ });
    fireEvent.pointerEnter(other);
    expect(screen.getByRole("status").textContent).toContain("W2XYZ");
    // A zero segment draws nothing.
    expect(other.querySelectorAll("path")).toHaveLength(1);
    fireEvent.pointerLeave(other);
    expect(screen.queryByRole("status")).toBeNull();
});

it("finds the nearest scatter point within reach, or steps through points by key", () => {
    render(
        <ScatterChart
            label="Kp against observations"
            xLabel="Kp"
            yLabel="Observations"
            color="#338ced"
            points={[
                { key: "b", x: 4, y: 10, title: "Second", rows: [{ key: "n", label: "Observations", value: "10" }] },
                { key: "a", x: 1, y: 0, title: "First", rows: [] },
            ]}
        />,
    );
    const plot = screen.getByRole("img", { name: /Kp against observations/ });

    fireEvent.keyDown(plot, { key: "ArrowRight" });
    expect(screen.getByRole("status").textContent).toContain("First");
    fireEvent.keyDown(plot, { key: "End" });
    expect(screen.getByRole("status").textContent).toContain("Second10Observations");
    fireEvent.keyDown(plot, { key: "ArrowLeft" });
    fireEvent.keyDown(plot, { key: "Home" });
    fireEvent.keyDown(plot, { key: "x" });
    expect(screen.getByRole("status").textContent).toContain("First");
    fireEvent.blur(plot);

    // Far from every point: nothing is picked.
    fireEvent.pointerMove(plot, { clientX: 300, clientY: 100 });
    expect(screen.queryByRole("status")).toBeNull();
    // The bottom-left point (x = 1 at the left edge, y = 0 at the baseline).
    fireEvent.pointerMove(plot, { clientX: 60, clientY: 182 });
    expect(screen.getByRole("status").textContent).toContain("First");
    fireEvent.pointerLeave(plot);
    expect(screen.queryByRole("status")).toBeNull();
});

function card(overrides: Partial<Parameters<typeof ChartCard>[0]> = {}) {
    return render(
        <ChartCard
            id="demo"
            title="Demo"
            subtitle="Sub"
            legend={[{ key: "a", label: "A", color: "#fff", shape: "line" }, { key: "b", label: "B", color: "#000", shape: "rect" }]}
            loading={false}
            error={null}
            empty={null}
            table={<DataTable caption="Rows" rows={[{ id: "r1", n: 3 }]} rowKey={(row) => row.id} columns={[
                { key: "id", label: "Id", render: (row) => row.id },
                { key: "n", label: "N", numeric: true, render: (row) => row.n },
            ]} />}
            {...overrides}
        >
            <p>Chart body</p>
        </ChartCard>,
    );
}

it("switches a card between chart and table", () => {
    card();
    expect(screen.getByRole("region", { name: "Demo" })).toBeTruthy();
    expect(screen.getByRole("list", { name: "Legend" }).textContent).toContain("AB");
    fireEvent.click(screen.getByRole("button", { name: "Show table" }));
    expect(screen.getByRole("table", { name: "Rows" }).textContent).toContain("r13");
    expect(screen.queryByText("Chart body")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show chart" }));
    expect(screen.getByText("Chart body")).toBeTruthy();
});

it("shows load, empty, error and reloading states", () => {
    const { rerender } = card({ loading: true, empty: "" });
    expect(screen.getByRole("status").textContent).toContain("Loading…");
    expect(screen.queryByRole("button", { name: "Show table" })).toBeNull();

    rerender(<ChartCard id="demo" title="Demo" loading={false} error={null} empty="Nothing here." table={null}>x</ChartCard>);
    expect(screen.getByText("Nothing here.")).toBeTruthy();

    rerender(<ChartCard id="demo" title="Demo" loading={false} error="Broke." empty={null} table={null}><p>Old chart</p></ChartCard>);
    expect(screen.getByRole("alert").textContent).toContain("Broke.");
    expect(screen.getByText("Old chart")).toBeTruthy();

    rerender(<ChartCard id="demo" title="Demo" loading error={null} empty={null} table={null} wide><p>Old chart</p></ChartCard>);
    expect(screen.getByText("Old chart").parentElement?.classList.contains("is-reloading")).toBe(true);
    expect(screen.getByRole("region", { name: "Demo" })?.classList.contains("chart-card--wide")).toBe(true);
    expect(screen.getByRole("region", { name: "Demo" }).getAttribute("aria-busy")).toBe("true");
});

it("sizes charts to their container", async () => {
    let notify: (entries: { contentRect: { width: number } }[]) => void = () => { };
    const disconnect = vi.fn();
    vi.stubGlobal("ResizeObserver", class {
        constructor(callback: typeof notify) { notify = callback; }
        observe() { }
        disconnect = disconnect;
    });
    const { container, unmount } = render(
        <LineChart label="Kp" times={times} series={[{ key: "kp", label: "Kp", color: "#d28e05", values: [1, 2, 3] }]} formatTime={String} formatValue={String} />,
    );
    const svg = () => container.querySelector("svg")!;
    expect(svg().getAttribute("width")).toBe("640");

    act(() => notify([{ contentRect: { width: 0 } }]));
    expect(svg().getAttribute("width")).toBe("640");
    act(() => notify([{ contentRect: { width: 412.7 } }]));
    expect(svg().getAttribute("width")).toBe("412");

    unmount();
    expect(disconnect).toHaveBeenCalled();
    vi.unstubAllGlobals();
});
