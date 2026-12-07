/** The QSO Story API (`POST /api/v1/qso-stories`, flags). */

export type StoryConfidence = "high" | "medium" | "low";
export type StoryStatus = "generated" | "cached" | "previous" | "unavailable";
export type SectionKind = "observation" | "explanation" | "context";
export type FlagCategory = "wrong" | "unclear" | "not_useful" | "offensive" | "other";

export interface EvidenceMetric {
    name: string;
    value: number | string | boolean | null;
    unit?: string | null;
    expected?: number | null;
}

/** The full evidence item (`expand=evidence`). */
export interface EvidenceDetail {
    window_start: string;
    window_end: string;
    metrics: EvidenceMetric[];
    source: { type: "observations" | "rollup" | "statistic" | "anomaly"; [key: string]: unknown };
    observations: {
        kind: "spots" | "solar_conditions";
        start_time: string;
        end_time: string;
        filters: Record<string, string | null>;
        retained: boolean;
    };
    confidence: { level: StoryConfidence; reasons?: string[] };
}

export interface EvidenceItem {
    id: string;
    kind: string;
    statement: string;
    confidence: StoryConfidence;
    detail: EvidenceDetail | null;
}

export interface EvidenceGap {
    kind: string;
    reason: string;
}

export interface StorySection {
    kind: SectionKind;
    text: string;
    citations: string[];
    sentences: { text: string; citations: string[] }[];
}

export interface QsoStory {
    id: string;
    subject: { type: string; start_time: string; end_time: string; [key: string]: unknown };
    headline: string;
    sections: StorySection[];
    confidence: StoryConfidence;
    enough_evidence: boolean;
    limitations: string;
    template: string;
    model: string;
    generated_at: string;
    evidence: EvidenceItem[];
    gaps: EvidenceGap[];
}

export interface StoryResult {
    status: StoryStatus;
    story: QsoStory | null;
    evidence: EvidenceItem[] | null;
    gaps: EvidenceGap[] | null;
    reason: string | null;
    message: string | null;
    retry_after_seconds: number | null;
}

export type StoryRequest = { anomaly_id: string } | { subject: { type: "window" | "path"; start_time: string; end_time: string; [key: string]: string } };

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

export class StoryRequestError extends Error {
    readonly status: number;
    readonly code: string | null;

    constructor(message: string, status: number, code: string | null) {
        super(message);
        this.status = status;
        this.code = code;
    }
}

const MESSAGES: Record<string, string> = {
    qso_stories_unavailable: "Stories aren't switched on here yet.",
    anomaly_not_found: "That anomaly no longer exists.",
    qso_story_not_found: "That story is no longer available.",
};

async function send<T>(path: string, body: unknown, signal?: AbortSignal, query?: Record<string, string>): Promise<T> {
    const url = new URL(path, API_BASE_URL);
    for (const [key, value] of Object.entries(query ?? {}))
        url.searchParams.set(key, value);
    const response = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
    if (!response.ok) {
        let code: string | null = null;
        try {
            code = ((await response.json()) as { error?: { code?: string } }).error?.code ?? null;
        }
        catch {
            // Not JSON.
        }
        throw new StoryRequestError((code && MESSAGES[code]) ?? `The story couldn't be loaded (${response.status}).`, response.status, code);
    }
    return response.json() as Promise<T>;
}

/** A story for the event, with each evidence item's full detail. */
export function requestStory(request: StoryRequest, regenerate: boolean, signal?: AbortSignal): Promise<StoryResult> {
    return send("/api/v1/qso-stories", { ...request, regenerate }, signal, { expand: "evidence" });
}

export function flagStory(id: string, category: FlagCategory, comment: string | null): Promise<{ received: boolean; message: string }> {
    return send(`/api/v1/qso-stories/${encodeURIComponent(id)}/flags`, comment ? { category, comment } : { category });
}
