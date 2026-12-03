/** Map [domainMin, domainMax] onto [rangeMin, rangeMax]. */
export function linearScale(domainMin: number, domainMax: number, rangeMin: number, rangeMax: number): (value: number) => number {
    const span = domainMax - domainMin;
    if (span === 0)
        return () => (rangeMin + rangeMax) / 2;
    return (value) => rangeMin + ((value - domainMin) / span) * (rangeMax - rangeMin);
}

function niceStep(span: number, count: number): number {
    const raw = span / Math.max(count, 1);
    const magnitude = 10 ** Math.floor(Math.log10(raw));
    const residual = raw / magnitude;
    const factor = residual >= 7.07 ? 10 : residual >= 3.16 ? 5 : residual >= 1.41 ? 2 : 1;
    return factor * magnitude;
}

/** Round ticks covering [min, max]; the first and last tick bound the axis. */
export function niceTicks(min: number, max: number, count = 4): number[] {
    if (!Number.isFinite(min) || !Number.isFinite(max))
        return [0, 1];
    if (min === max) {
        if (min === 0)
            return [0, 1];
        const pad = Math.abs(min) * 0.5;
        return niceTicks(min - pad, max + pad, count);
    }
    const step = niceStep(max - min, count);
    const start = Math.floor(min / step) * step;
    const ticks: number[] = [];
    for (let tick = start; tick < max + step / 2; tick += step)
        ticks.push(Number(tick.toPrecision(12)));
    if (ticks[ticks.length - 1] < max)
        ticks.push(Number((ticks[ticks.length - 1] + step).toPrecision(12)));
    return ticks;
}

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const TIME_STEPS = [HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY];

/** UTC-aligned time ticks, at most ``count`` of them, inside [start, end]. */
export function timeTicks(start: number, end: number, count = 6): number[] {
    const step = TIME_STEPS.find((candidate) => (end - start) / candidate <= count) ?? TIME_STEPS[TIME_STEPS.length - 1];
    const ticks: number[] = [];
    for (let tick = Math.ceil(start / step) * step; tick <= end; tick += step)
        ticks.push(tick);
    return ticks;
}

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const full = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });

/** Full under 10,000; compact (12.9K) above, as one style per axis. */
export function formatAxisNumber(value: number, axisMax: number): string {
    return Math.abs(axisMax) >= 10_000 ? compact.format(value) : full.format(value);
}

export function formatCount(value: number): string {
    return Math.abs(value) >= 100_000 ? compact.format(value) : value.toLocaleString("en-US");
}

export function formatNumber(value: number): string {
    return full.format(value);
}

export function formatSnr(value: number | null): string {
    return value === null ? "No SNR" : `${value.toFixed(1)} dB`;
}

/** Tick label: hours for spans within two days, dates beyond that. */
export function formatTimeTick(time: number, spanMs: number): string {
    const date = new Date(time);
    if (spanMs <= 2 * DAY && date.getUTCHours() !== 0)
        return `${String(date.getUTCHours()).padStart(2, "0")}:00`;
    return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(date);
}

/** Tooltip and table label for one bucket. */
export function formatBucket(time: number, resolution: "hour" | "day"): string {
    return new Intl.DateTimeFormat("en-US", {
        timeZone: "UTC",
        month: "short",
        day: "numeric",
        ...(resolution === "hour" ? { hour: "2-digit", minute: "2-digit", hourCycle: "h23" } as const : {}),
    }).format(new Date(time)) + (resolution === "hour" ? " UTC" : "");
}
