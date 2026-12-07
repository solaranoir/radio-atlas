import type { EvidenceItem, QsoStory, StoryResult } from "../api/qsoStories";

export const KP = "ev_kp";
export const BAND = "ev_band";

export function evidence(id: string, statement: string, retained = true): EvidenceItem {
    return {
        id,
        kind: id === KP ? "solar_condition" : "band_activity",
        statement,
        confidence: "high",
        detail: {
            window_start: "2026-11-20T14:00:00Z",
            window_end: "2026-11-20T15:00:00Z",
            metrics: [{ name: "observation_count", value: 41230, unit: "reports", expected: 20000 }],
            source: { type: "rollup", table: "analytics_band_hourly" },
            observations: { kind: "spots", start_time: "2026-11-20T14:00:00Z", end_time: "2026-11-20T15:00:00Z", filters: { band: "20m" }, retained },
            confidence: { level: "high" },
        },
    };
}

export const EVIDENCE = [
    evidence(BAND, "20m FT8 had 41,230 reports from 1,812 senders, 14:00-15:00 UTC."),
    evidence(KP, "Kp reached 7 at 14:40 UTC.", false),
];

export function story(overrides: Partial<QsoStory> = {}): QsoStory {
    return {
        id: "8d2c6e1a-0b7f-4c1e-9a43-5f6e2d1c7b90",
        subject: { type: "anomaly", start_time: "2026-11-20T14:00:00Z", end_time: "2026-11-20T15:00:00Z" },
        headline: "A geomagnetic storm reshaped 20m FT8 activity",
        sections: [
            { kind: "observation", text: "", citations: [BAND], sentences: [{ text: "20m FT8 had 41,230 reports.", citations: [BAND] }] },
            { kind: "explanation", text: "", citations: [KP], sentences: [{ text: "Kp reached 7 at 14:40 UTC.", citations: [KP] }, { text: "A storm this strong likely changed paths.", citations: [KP, BAND] }] },
            { kind: "context", text: "", citations: [], sentences: [{ text: "Kp runs from 0 to 9.", citations: [] }] },
        ],
        confidence: "medium",
        enough_evidence: true,
        limitations: "The evidence does not show which paths changed.",
        template: "qso_story@1",
        model: "claude-haiku-5-5",
        generated_at: "2026-12-06T15:00:00Z",
        evidence: EVIDENCE,
        gaps: [],
        ...overrides,
    };
}

export function result(overrides: Partial<StoryResult> = {}): StoryResult {
    return { status: "generated", story: story(), evidence: null, gaps: null, reason: null, message: null, retry_after_seconds: null, ...overrides };
}
