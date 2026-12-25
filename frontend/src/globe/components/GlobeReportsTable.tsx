import { useId, useState } from "react";
import type { RadioObservation } from "../../api/observations";
import { DataTable } from "../../statistics/charts/ChartCard";

const TIME = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "UTC" });

function station(callsign: string, grid: string | null): string {
    return grid ? `${callsign} (${grid})` : callsign;
}

/**
 * The reports drawn on the globe, as a table: the text alternative for the
 * canvas (Phase 5 Story 1.3, audit finding A11Y-01). It shows the same
 * filtered reports the globe draws, newest first, and is closed by default.
 */
export function GlobeReportsTable({ observations }: { observations: readonly RadioObservation[] }) {
    const [open, setOpen] = useState(false);
    const regionId = useId();
    const newestFirst = [...observations].sort((a, b) => b.observed_at.localeCompare(a.observed_at));
    return (
        <section className="globe-reports" aria-label="Reports on the globe">
            <button type="button" className="secondary-button" aria-expanded={open} aria-controls={regionId} onClick={() => setOpen(!open)}>
                {open ? "Hide reports table" : `Show reports as a table (${observations.length.toLocaleString()})`}
            </button>
            <div id={regionId} hidden={!open}>
                {open && (observations.length ? (
                    <DataTable<RadioObservation>
                        caption={`${observations.length.toLocaleString()} reports on the globe, newest first`}
                        rows={newestFirst}
                        rowKey={(row) => String(row.id)}
                        columns={[
                            { key: "time", label: "Time (UTC)", render: (row) => TIME.format(new Date(row.observed_at)) },
                            { key: "band", label: "Band", render: (row) => `${row.band ?? "—"} ${row.mode}` },
                            { key: "from", label: "Heard from", render: (row) => station(row.sender_callsign, row.sender_grid) },
                            { key: "to", label: "Heard by", render: (row) => station(row.receiver_callsign, row.receiver_grid) },
                            { key: "snr", label: "SNR (dB)", numeric: true, render: (row) => row.snr_db === null ? "—" : String(row.snr_db) },
                        ]}
                    />
                ) : <p className="globe-reports__empty">No reports match the current filters.</p>)}
            </div>
        </section>
    );
}
