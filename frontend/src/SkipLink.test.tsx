// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { CONTENT_ID, SkipLink } from "./SkipLink";

afterEach(cleanup);

it("moves focus to the view's content without changing the route", () => {
    window.location.hash = "#/statistics";
    render(<><SkipLink /><div id={CONTENT_ID} tabIndex={-1}>Content</div></>);

    const link = screen.getByRole("link", { name: "Skip to content" });
    const event = fireEvent.click(link);

    expect(event).toBe(false); // default prevented: the hash route stays
    expect(document.activeElement?.id).toBe(CONTENT_ID);
    expect(window.location.hash).toBe("#/statistics");
});

it("falls back to the link's default when a view has no content target", () => {
    render(<SkipLink />);

    expect(fireEvent.click(screen.getByRole("link", { name: "Skip to content" }))).toBe(true);
});
