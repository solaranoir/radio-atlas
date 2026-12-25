// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { observationFixture } from "../../timeline/testFixtures";
import { GlobeReportsTable } from "./GlobeReportsTable";

afterEach(cleanup);

it("lists the globe's reports newest first when opened", () => {
    render(<GlobeReportsTable observations={[observationFixture(1, "2026-01-01T00:05:00Z"), observationFixture(2, "2026-01-01T00:10:30Z")]} />);

    const toggle = screen.getByRole("button", { name: "Show reports as a table (2)" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("table")).toBeNull();

    fireEvent.click(toggle);

    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const table = screen.getByRole("table", { name: "2 reports on the globe, newest first" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1].textContent).toContain("00:10:30");
    expect(rows[2].textContent).toContain("00:05:00");
    expect(screen.getByRole("region", { name: "2 reports on the globe, newest first" }).tabIndex).toBe(0);

    fireEvent.click(screen.getByRole("button", { name: "Hide reports table" }));
    expect(screen.queryByRole("table")).toBeNull();
});

it("says when no reports match the filters", () => {
    render(<GlobeReportsTable observations={[]} />);

    fireEvent.click(screen.getByRole("button", { name: "Show reports as a table (0)" }));

    expect(screen.getByText("No reports match the current filters.")).toBeTruthy();
});
