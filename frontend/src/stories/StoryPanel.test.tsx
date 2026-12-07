// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { StoryPanel } from "./StoryPanel";
import { EVIDENCE, result, story } from "./testFixtures";

let bodies: { url: URL; body: Record<string, unknown> }[] = [];
let respond: (url: URL, body: Record<string, unknown>) => { ok: boolean; status: number; json: () => Promise<unknown> };

function ok(value: unknown) {
    return { ok: true, status: 200, json: async () => value };
}

async function settle() {
    await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
    });
}

function renderPanel(onShowTime?: (start: string) => void) {
    const onClose = vi.fn();
    render(<StoryPanel storyKey="a1" request={{ anomaly_id: "a1" }} title="20m FT8" onClose={onClose} onShowTime={onShowTime} />);
    return onClose;
}

beforeEach(() => {
    bodies = [];
    respond = () => ok(result());
    vi.stubGlobal("fetch", async (url: URL, init: RequestInit) => {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        bodies.push({ url, body });
        return respond(url, body);
    });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => { callback(0); return 0; });
});

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

it("shows the AI story apart from the evidence, with its confidence", async () => {
    renderPanel();
    expect(screen.getByRole("status").textContent).toMatch(/Writing the story/);
    await settle();

    const ai = screen.getByRole("article", { name: "Written by AI" });
    expect(within(ai).getByText(/Written by claude-haiku-5-5 from the evidence below/)).toBeTruthy();
    expect(within(ai).getByText("Medium confidence")).toBeTruthy();
    expect(within(ai).getByRole("heading", { name: "A geomagnetic storm reshaped 20m FT8 activity" })).toBeTruthy();
    expect(within(ai).getAllByRole("heading", { level: 5 }).map((heading) => heading.textContent)).toEqual(["What was observed", "What may explain it", "Background"]);
    expect(within(ai).getByText(/Limits:/).parentElement?.textContent).toBe("Limits: The evidence does not show which paths changed.");

    const evidence = screen.getByRole("region", { name: "Observed evidence" });
    expect(within(evidence).getByText("Measured by Radio Atlas, not written by AI.")).toBeTruthy();
    expect(ai.contains(evidence)).toBe(false);
});

it("opens the cited evidence from a citation marker and moves focus to it", async () => {
    renderPanel();
    await settle();
    const markers = screen.getAllByRole("button", { name: /^Evidence \d/ });
    expect(markers.map((marker) => marker.textContent)).toEqual(["1", "2", "2", "1"]);

    fireEvent.click(screen.getAllByRole("button", { name: "Evidence 2: Kp reached 7 at 14:40 UTC." })[0]);
    const item = document.activeElement as HTMLElement;
    expect(item.tagName).toBe("LI");
    expect(within(item).getByRole("button", { expanded: true }).textContent).toBe("2Kp reached 7 at 14:40 UTC.");
    expect(within(item).getByText("The raw reports for this time have aged out; this summary is the record.")).toBeTruthy();
});

it("shows evidence detail and replays its time when reports are kept", async () => {
    const onShowTime = vi.fn();
    renderPanel(onShowTime);
    await settle();
    const toggle = screen.getByRole("button", { name: /^120m FT8 had 41,230 reports/ });
    fireEvent.click(toggle);
    expect(screen.getByText("observation count: 41,230 reports (typical 20,000 reports)")).toBeTruthy();
    expect(screen.getByText("2026-11-20 14:00 UTC to 2026-11-20 15:00 UTC · Hourly totals (analytics_band_hourly)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Replay from 2026-11-20 14:00 UTC" }));
    expect(onShowTime).toHaveBeenCalledWith("2026-11-20T14:00:00Z");

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
});

it("shows the evidence alone, with gaps, when no story could be written", async () => {
    respond = () => ok(result({ status: "unavailable", story: null, evidence: EVIDENCE, gaps: [{ kind: "solar_condition", reason: "No solar flux readings for this time." }], reason: "provider_unavailable", message: "The story writer is busy. Here is what was measured." }));
    renderPanel();
    await settle();
    expect(screen.queryByRole("article", { name: "Written by AI" })).toBeNull();
    expect(screen.getByText("The story writer is busy. Here is what was measured.")).toBeTruthy();
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toContain("No solar flux readings for this time.");
});

it("serves a previous story with the reason, and regenerates on request", async () => {
    respond = (_url, body) => ok(body.regenerate
        ? result({ story: story({ headline: "A new take" }) })
        : result({ status: "previous", message: "A newer story couldn't be written, so this is the last one." }));
    renderPanel();
    await settle();
    expect(screen.getByText("A newer story couldn't be written, so this is the last one.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Write a new story" }));
    expect((screen.getByRole("button", { name: "Write a new story" }) as HTMLButtonElement).disabled).toBe(true);
    await settle();
    expect(bodies.at(-1)?.body).toEqual({ anomaly_id: "a1", regenerate: true });
    expect(screen.getByRole("heading", { name: "A new take" })).toBeTruthy();
});

it("flags a story for review", async () => {
    respond = (url) => url.pathname.endsWith("/flags") ? ok({ received: true, message: "Thanks. Someone will review this story." }) : ok(result());
    renderPanel();
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Flag a problem" }));
    const form = screen.getByRole("form", { name: "Flag this story" });
    fireEvent.change(within(form).getByLabelText("What's the problem?"), { target: { value: "unclear" } });
    fireEvent.change(within(form).getByLabelText("Details (optional)"), { target: { value: "  Too technical.  " } });
    fireEvent.submit(form);
    await settle();
    expect(bodies.at(-1)?.body).toEqual({ category: "unclear", comment: "Too technical." });
    expect(document.activeElement?.textContent).toBe("Thanks. Someone will review this story.");
});

it("keeps the flag form open with the error when sending fails, and can cancel", async () => {
    respond = (url) => url.pathname.endsWith("/flags") ? { ok: false, status: 404, json: async () => ({ error: { code: "qso_story_not_found" } }) } : ok(result());
    renderPanel();
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Flag a problem" }));
    fireEvent.submit(screen.getByRole("form", { name: "Flag this story" }));
    await settle();
    expect(screen.getByRole("alert").textContent).toBe("That story is no longer available.");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("form")).toBeNull();
});

it("says when stories are off, and retries", async () => {
    respond = () => ({ ok: false, status: 503, json: async () => ({ error: { code: "qso_stories_unavailable" } }) });
    renderPanel();
    await settle();
    expect(screen.getByRole("alert").textContent).toMatch(/^Stories aren't switched on here yet\./);

    respond = () => ok(result());
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await settle();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(bodies.at(-1)?.body).toEqual({ anomaly_id: "a1", regenerate: false });
});

it("closes with Escape or Close", async () => {
    const onClose = renderPanel();
    await settle();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(2);
});
