import type { EvidenceDetail, EvidenceMetric, FlagCategory, SectionKind, StoryConfidence } from "../api/qsoStories";

export const SECTION_TITLES: Record<SectionKind, string> = {
    observation: "What was observed",
    explanation: "What may explain it",
    context: "Background",
};

export const CONFIDENCE_WORDS: Record<StoryConfidence, string> = {
    high: "High confidence",
    medium: "Medium confidence",
    low: "Low confidence",
};

export const FLAG_CATEGORIES: { value: FlagCategory; label: string }[] = [
    { value: "wrong", label: "It's wrong" },
    { value: "unclear", label: "It's unclear" },
    { value: "not_useful", label: "It isn't useful" },
    { value: "offensive", label: "It's offensive" },
    { value: "other", label: "Something else" },
];

function humanize(name: string): string {
    return name.replace(/_/g, " ");
}

export function formatMetric(metric: EvidenceMetric): string {
    const value = typeof metric.value === "number" ? metric.value.toLocaleString("en-US", { maximumFractionDigits: 2 }) : String(metric.value ?? "—");
    const unit = metric.unit ? ` ${metric.unit}` : "";
    const expected = metric.expected !== null && metric.expected !== undefined
        ? ` (typical ${metric.expected.toLocaleString("en-US", { maximumFractionDigits: 2 })}${unit})`
        : "";
    return `${humanize(metric.name)}: ${value}${unit}${expected}`;
}

export function describeSource(source: EvidenceDetail["source"]): string {
    switch (source.type) {
        case "rollup":
            return `Hourly totals (${String(source.table ?? "rollup")})`;
        case "statistic":
            return `Statistics (${String(source.statistic ?? "")})`;
        case "anomaly":
            return `Anomaly detector ${String(source.detector_version ?? "")}`.trim();
        default:
            return "Raw reports";
    }
}

export function formatUtc(iso: string): string {
    return `${new Date(iso).toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

export function evidenceAnchor(panelId: string, evidenceId: string): string {
    return `${panelId}-${evidenceId}`;
}
