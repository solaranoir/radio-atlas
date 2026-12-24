import { memo, useMemo } from "react";
import { TOP_STATION_LIMIT, type StationStatistics } from "../api/statistics";
import type { Resource } from "./useStatistics";
import { BarChart } from "./charts/BarChart";
import { ChartCard, DataTable } from "./charts/ChartCard";
import { RECEIVED_COLOR, SENT_COLOR } from "./palette";
import { formatCount, formatSnr } from "./scale";

interface StationSectionProps {
    stations: Resource<StationStatistics[]>;
    callsign: string | null;
    rangeLabel: string;
}

const EMPTY_STATIONS: StationStatistics[] = [];

export const StationSection = memo(function StationSection({ stations, callsign, rangeLabel }: StationSectionProps) {
    const rows = stations.data ?? EMPTY_STATIONS;
    const empty = stations.data === null
        ? ""
        : rows.length
            ? null
            : callsign ? `${callsign} has no reports in this range.` : "No station activity in this range.";
    const title = callsign ? `Station ${callsign}` : `Top ${TOP_STATION_LIMIT} stations`;
    const barRows = useMemo(
        () => rows.map((row) => ({
            key: row.callsign,
            label: row.callsign,
            segments: [
                { key: "sent", label: "Sent", value: row.activity.sender_activity, color: SENT_COLOR },
                { key: "received", label: "Received", value: row.activity.receiver_activity, color: RECEIVED_COLOR },
            ],
            details: [{ key: "snr", label: "Average SNR", value: formatSnr(row.signal_quality.average_snr_db) }],
        })),
        [rows],
    );

    return (
        <ChartCard
            id="station-activity"
            title={title}
            subtitle={`Reports sent and received, ${rangeLabel}, all bands and modes (station totals are not split by band)`}
            legend={[
                { key: "sent", label: "Sent (heard by others)", color: SENT_COLOR, shape: "rect" },
                { key: "received", label: "Received (heard others)", color: RECEIVED_COLOR, shape: "rect" },
            ]}
            loading={stations.loading}
            error={stations.error}
            empty={empty}
            table={(
                <DataTable<StationStatistics>
                    caption="Station reports sent and received"
                    rows={rows}
                    rowKey={(row) => row.callsign}
                    columns={[
                        { key: "callsign", label: "Callsign", render: (row) => row.callsign },
                        { key: "sent", label: "Sent", numeric: true, render: (row) => formatCount(row.activity.sender_activity) },
                        { key: "received", label: "Received", numeric: true, render: (row) => formatCount(row.activity.receiver_activity) },
                        { key: "total", label: "Total", numeric: true, render: (row) => formatCount(row.activity.total_station_activity) },
                        { key: "snr", label: "Average SNR", numeric: true, render: (row) => formatSnr(row.signal_quality.average_snr_db) },
                    ]}
                />
            )}
        >
            <BarChart
                label={`${title}: reports sent and received`}
                formatValue={formatCount}
                rows={barRows}
            />
        </ChartCard>
    );
});
