// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App";
import { AppNav } from "./AppNav";
import { viewForHash } from "./appView";

vi.mock("./globe/components/GlobeRenderer", () => ({ GlobeRenderer: () => <p>Globe view</p> }));
vi.mock("./statistics/StatisticsDashboard", () => ({ StatisticsDashboard: () => <p>Statistics view</p> }));

afterEach(() => {
    cleanup();
    window.location.hash = "";
});

it("reads the view from the URL hash", () => {
    expect(viewForHash("")).toBe("globe");
    expect(viewForHash("#/")).toBe("globe");
    expect(viewForHash("#/statistics")).toBe("statistics");
    expect(viewForHash("#statistics?band=20m")).toBe("statistics");
    expect(viewForHash("#/elsewhere")).toBe("globe");
});

it("switches views when the hash changes", async () => {
    render(<App />);
    expect(screen.getByText("Globe view")).toBeTruthy();

    await act(async () => {
        window.location.hash = "#/statistics";
        window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(screen.getByText("Statistics view")).toBeTruthy();
});

it("marks the current view in the navigation", () => {
    render(<AppNav current="statistics" />);
    const links = screen.getAllByRole("link");
    expect(links.map((link) => [link.textContent, link.getAttribute("href"), link.getAttribute("aria-current")])).toEqual([
        ["Globe", "#/", null],
        ["Statistics", "#/statistics", "page"],
    ]);
});
