import type { ForecastHour } from "../api/forecasts";
import { ChartTooltip } from "../statistics/charts/ChartCard";
import { hourRows, hourTitle } from "./presentation";

/** The tooltip for one forecast hour, shared by the grid and the charts. */
export function HourTooltip({ hour, x, y, width, label }: { hour: ForecastHour; x: number; y: number; width: number; label?: string }) {
    const title = label ? `${label}, ${hourTitle(hour)}` : hourTitle(hour);
    return <ChartTooltip title={title} rows={hourRows(hour)} x={x} y={y} width={width} />;
}
