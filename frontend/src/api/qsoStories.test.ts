import { afterEach, expect, it, vi } from "vitest";
import { flagStory, requestStory, StoryRequestError } from "./qsoStories";

interface Sent {
    url: URL;
    init: RequestInit;
}

function stub(body: unknown, ok = true, status = 200) {
    const sent: Sent[] = [];
    vi.stubGlobal("fetch", async (url: URL, init: RequestInit) => {
        sent.push({ url, init });
        return { ok, status, json: async () => body };
    });
    return sent;
}

afterEach(() => vi.unstubAllGlobals());

it("asks for an anomaly's story with its evidence expanded", async () => {
    const sent = stub({ status: "cached" });
    await requestStory({ anomaly_id: "a1" }, false);
    await requestStory({ anomaly_id: "a1" }, true);
    expect(sent[0].url.pathname).toBe("/api/v1/qso-stories");
    expect(sent[0].url.searchParams.get("expand")).toBe("evidence");
    expect(sent[0].init.method).toBe("POST");
    expect(JSON.parse(String(sent[0].init.body))).toEqual({ anomaly_id: "a1", regenerate: false });
    expect(JSON.parse(String(sent[1].init.body))).toEqual({ anomaly_id: "a1", regenerate: true });
});

it("flags a story, with a comment only when there is one", async () => {
    const sent = stub({ received: true, message: "Thanks." });
    await flagStory("s/1", "wrong", "Kp was 2.");
    await flagStory("s1", "unclear", null);
    expect(sent[0].url.pathname).toBe("/api/v1/qso-stories/s%2F1/flags");
    expect(JSON.parse(String(sent[0].init.body))).toEqual({ category: "wrong", comment: "Kp was 2." });
    expect(JSON.parse(String(sent[1].init.body))).toEqual({ category: "unclear" });
});

it("explains known errors in words and keeps others generic", async () => {
    stub({ error: { code: "qso_stories_unavailable", message: "off" } }, false, 503);
    await expect(requestStory({ anomaly_id: "a1" }, false)).rejects.toMatchObject({ message: "Stories aren't switched on here yet.", status: 503, code: "qso_stories_unavailable" });

    stub({ error: { code: "anomaly_not_found" } }, false, 404);
    await expect(requestStory({ anomaly_id: "a1" }, false)).rejects.toThrow("That anomaly no longer exists.");

    vi.stubGlobal("fetch", async () => ({ ok: false, status: 500, json: async () => { throw new SyntaxError("html"); } }));
    const error = await requestStory({ anomaly_id: "a1" }, false).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(StoryRequestError);
    expect(error).toMatchObject({ message: "The story couldn't be loaded (500).", code: null });
});
