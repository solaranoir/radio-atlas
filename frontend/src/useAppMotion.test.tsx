// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useGlobeStore } from "./globe/state/globeStore";
import { useAppMotion } from "./useAppMotion";

afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
    act(() => useGlobeStore.getState().setMotionPreference("system"));
});

function systemPrefersReduced(matches: boolean) {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
}

it("follows the system preference while the setting is System", () => {
    systemPrefersReduced(true);
    renderHook(useAppMotion);

    expect(document.documentElement.dataset.motion).toBe("reduced");
});

it("lets the Animation setting override the system, across the app", () => {
    systemPrefersReduced(false);
    renderHook(useAppMotion);
    expect(document.documentElement.dataset.motion).toBe("full");

    act(() => useGlobeStore.getState().setMotionPreference("reduced"));

    expect(document.documentElement.dataset.motion).toBe("reduced");
});

it("assumes full motion where matchMedia doesn't exist", () => {
    vi.stubGlobal("matchMedia", undefined);
    renderHook(useAppMotion);

    expect(document.documentElement.dataset.motion).toBe("full");
});
