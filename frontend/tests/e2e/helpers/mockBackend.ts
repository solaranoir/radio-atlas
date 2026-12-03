import type { Page, WebSocketRoute } from "@playwright/test";

/**
 * A scripted Radio Atlas API for browser tests: live reports, the timeline,
 * replay sessions and their stream, and the statistics endpoints.
 *
 * Every handler can be delayed to imitate a slow network, and the replay
 * stream is a mocked WebSocket the test drives frame by frame.
 */

export const HISTORY_START = "2026-11-29T00:00:00Z";
export const HISTORY_END = "2026-11-29T02:00:00Z";
export const PEAK = "2026-11-29T01:00:00Z";

export interface Delays {
    timeline?: number;
    seek?: number;
    control?: number;
    replayWindow?: number;
    statistics?: number;
}

export interface Observation {
    id: number;
    provider_id: number;
    sequence_number: number;
    sender_callsign: string;
    receiver_callsign: string;
    sender_grid: string;
    receiver_grid: string;
    frequency_hz: number;
    band: string;
    mode: string;
    snr_db: number;
    observed_at: string;
    transmitted_at: null;
}

export function observation(id: number, observedAt: string, band = "20m"): Observation {
    return {
        id, provider_id: 1, sequence_number: id,
        sender_callsign: `K${id}ABC`, receiver_callsign: "W1AW",
        sender_grid: "DM26", receiver_grid: "FN31",
        frequency_hz: 14_074_000, band, mode: "FT8", snr_db: -10,
        observed_at: observedAt, transmitted_at: null,
    };
}

export function shift(timestamp: string, minutes: number): string {
    return new Date(Date.parse(timestamp) + minutes * 60_000).toISOString();
}

/** The timeline's own format, e.g. "Nov 29, 2026, 01:00:00". */
export function timelineTime(timestamp: string): string {
    return new Intl.DateTimeFormat("en-US", {
        timeZone: "UTC", month: "short", day: "numeric", year: "numeric",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
    }).format(new Date(timestamp));
}

const pause = (milliseconds = 0) => new Promise((done) => setTimeout(done, milliseconds));

const json = (body: unknown) => ({ status: 200, contentType: "application/json", body: JSON.stringify(body) });

export interface MockBackend {
    /** Streams opened by the page, newest last. */
    sockets: WebSocketRoute[];
    /** Replay session PATCH bodies in order. */
    controls: { action: string; position?: string; speed?: number }[];
    session: { position: string; state: string; speed: number } | null;
    /** Send one replay frame on the newest stream. */
    sendFrame(frame: { position: string; state?: string; observations?: Observation[] }): void;
    /** Wait until the page has opened `count` replay streams. */
    waitForSockets(count: number): Promise<void>;
}

export async function mockBackend(page: Page, delays: Delays = {}): Promise<MockBackend> {
    const backend: MockBackend = {
        sockets: [],
        controls: [],
        session: null,
        sendFrame(frame) {
            backend.sockets.at(-1)?.send(JSON.stringify({
                session_id: "e2e", state: "playing", observations: [], ...frame,
            }));
        },
        async waitForSockets(count) {
            for (let attempt = 0; attempt < 200 && backend.sockets.length < count; attempt += 1)
                await pause(25);
            if (backend.sockets.length < count)
                throw new Error(`Expected ${count} replay streams, saw ${backend.sockets.length}`);
        },
    };

    const now = Date.now();
    const liveAt = (minutesAgo: number) => new Date(now - minutesAgo * 60_000).toISOString();

    await page.route("**/api/v1/anomalies?*", (route) => route.fulfill(json([])));

    await page.route("**/api/v1/observations?*", async (route) => {
        const url = new URL(route.request().url());
        const end = url.searchParams.get("end_time");
        if (!end) {
            // Live reports: three in the last quarter hour.
            await route.fulfill(json([observation(1, liveAt(5)), observation(2, liveAt(10)), observation(3, liveAt(15))]));
            return;
        }
        // Reports just before a replay position.
        await pause(delays.replayWindow);
        await route.fulfill(json([observation(101, shift(end, -5)), observation(102, shift(end, -10))]));
    });

    await page.route("**/api/v1/timeline*", async (route) => {
        await pause(delays.timeline);
        await route.fulfill(json({
            schema_version: 1,
            generated_at: HISTORY_END,
            history: { start_time: HISTORY_START, end_time: HISTORY_END },
            start_time: HISTORY_START,
            end_time: HISTORY_END,
            source_resolution: "hour",
            bucket_seconds: 3600,
            density_coverage: "band_resolved_observations",
            aggregation_status: "not_applicable",
            next_event_cursor: null,
            buckets: [
                { start_time: HISTORY_START, end_time: PEAK, observation_count: 120, normalized_density: 0.4 },
                { start_time: PEAK, end_time: HISTORY_END, observation_count: 300, normalized_density: 1 },
            ],
            events: [{
                id: "peak", source: "timeline_activity", event_type: "activity_peak", label: "Activity peak",
                severity: "info", start_time: PEAK, end_time: HISTORY_END, observation_count: 300, metadata: {},
            }],
        }));
    });

    const sessionBody = () => ({
        session_id: "e2e", start_time: HISTORY_START, end_time: HISTORY_END,
        created_at: HISTORY_END, updated_at: HISTORY_END, ...backend.session,
    });

    await page.route("**/api/v1/replay/sessions", async (route) => {
        backend.session = { position: HISTORY_START, state: "paused", speed: 1 };
        await route.fulfill(json(sessionBody()));
    });

    await page.route("**/api/v1/replay/sessions/*", async (route) => {
        const body = route.request().postDataJSON() as { action: string; position?: string; speed?: number };
        backend.controls.push(body);
        await pause(body.action === "seek" ? delays.seek : delays.control);
        const session = backend.session ?? { position: HISTORY_START, state: "paused", speed: 1 };
        if (body.action === "seek" && body.position) {
            session.position = body.position;
            session.state = "paused";
        }
        if (body.action === "play")
            session.state = "playing";
        if (body.action === "pause")
            session.state = "paused";
        if (body.action === "speed" && body.speed)
            session.speed = body.speed;
        backend.session = session;
        await route.fulfill(json(sessionBody()));
    });

    // Not connected to a server: the page's socket opens and the test sends frames.
    await page.routeWebSocket(/\/api\/v1\/replay\/sessions\/[^/]+\/stream$/, (socket) => {
        backend.sockets.push(socket);
    });

    const hour = Math.floor(now / 3_600_000) * 3_600_000;
    const bucket = (hoursAgo: number) => new Date(hour - hoursAgo * 3_600_000).toISOString().replace(".000Z", "Z");
    const bandRow = (hoursAgo: number, band: string, count: number) => ({
        bucket_start: bucket(hoursAgo), bucket_end: bucket(hoursAgo - 1), resolution: "hour", band, mode: "FT8",
        activity: { observation_count: count, active_station_count: 1, baseline_observation_count: null, opening_strength: null },
        signal_quality: { snr_sample_count: count, snr_coverage: null, average_snr_db: -10, minimum_snr_db: null, maximum_snr_db: null },
    });

    await page.route("**/api/v1/statistics/**", async (route) => {
        const url = new URL(route.request().url());
        await pause(delays.statistics);
        const endpoint = url.pathname.split("/").pop();
        if (endpoint === "bands") {
            const band = url.searchParams.get("band");
            const rows = [bandRow(3, "20m", 40), bandRow(2, "10m", 10), bandRow(1, "20m", 20)];
            await route.fulfill(json(rows.filter((row) => !band || row.band === band)));
            return;
        }
        if (endpoint === "stations") {
            await route.fulfill(json([{
                callsign: "K1ABC",
                activity: { sender_activity: 30, receiver_activity: 12, total_station_activity: 42 },
                signal_quality: { snr_sample_count: 0, snr_coverage: null, average_snr_db: null, minimum_snr_db: null, maximum_snr_db: null },
            }]));
            return;
        }
        await route.fulfill(json({
            observation_type: url.searchParams.get("observation_type") ?? "kp_index",
            activity: { correlation: 0.5, sample_count: 2 },
            signal_quality: { correlation: null, sample_count: 0 },
            points: [
                { bucket_start: bucket(3), solar_value: 2, observation_count: 40, average_snr_db: -10 },
                { bucket_start: bucket(1), solar_value: 3, observation_count: 20, average_snr_db: -10 },
            ],
        }));
    });

    return backend;
}

/** The observation count in the globe's Information panel. */
export function globeObservationCount(page: Page) {
    return page.getByText("Information").locator("..").getByText("Observations").locator("..").locator("dd");
}
