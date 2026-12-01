"""Link a stored anomaly to the observations it was scored from (Story 5.4).

Each event dimension maps to an exact filter over the raw tables that the
rollups were built from, over the event's half-open bucket ``[start, end)``:

- band events: spots with the same band and mode (matches ``analytics_band_*``)
- station events: spots where the callsign is the sender or receiver,
  according to the event's direction (matches ``analytics_station_*``)
- solar events: ``solar_conditions`` rows of the event's observation type

Raw spots are only kept for the retention window, so a link can point at
observations that no longer exist. The stored evidence stays self-contained.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import Select, select

from app.analytics.anomalies.models import DimensionKey
from app.infrastructure.database.models import AnomalyEvent, SolarCondition, Spot

SourceKind = Literal["spots", "solar_conditions"]


@dataclass(frozen=True)
class SourceSpec:
    kind: SourceKind
    start_time: datetime
    end_time: datetime  # exclusive
    filters: dict[str, str]


def source_spec(event: AnomalyEvent) -> SourceSpec:
    dimension = DimensionKey.parse(event.dimension_type, event.dimension_key)
    if dimension.dimension_type == "band":
        kind: SourceKind = "spots"
        filters = {"band": dimension.primary, "mode": dimension.secondary}
    elif dimension.dimension_type == "station":
        kind = "spots"
        filters = {"callsign": dimension.primary, "direction": dimension.secondary}
    else:
        kind = "solar_conditions"
        filters = {"observation_type": dimension.primary}
    return SourceSpec(kind, event.bucket_start, event.bucket_end, filters)


def spot_query(spec: SourceSpec) -> Select[tuple[Spot]]:
    if spec.kind != "spots":
        raise ValueError(f"Not a spot source: {spec.kind}")
    query = select(Spot).where(
        Spot.observed_at >= spec.start_time,
        Spot.observed_at < spec.end_time,
    )
    if "band" in spec.filters:
        query = query.where(Spot.band == spec.filters["band"], Spot.mode == spec.filters["mode"])
    else:
        sender = spec.filters["direction"] == "sender"
        callsign = Spot.sender_callsign if sender else Spot.receiver_callsign
        query = query.where(callsign == spec.filters["callsign"])
    return query.order_by(Spot.observed_at, Spot.id)


def solar_query(spec: SourceSpec) -> Select[tuple[SolarCondition]]:
    if spec.kind != "solar_conditions":
        raise ValueError(f"Not a solar source: {spec.kind}")
    return (
        select(SolarCondition)
        .where(
            SolarCondition.observation_type == spec.filters["observation_type"],
            SolarCondition.observed_at >= spec.start_time,
            SolarCondition.observed_at < spec.end_time,
        )
        .order_by(SolarCondition.observed_at, SolarCondition.id)
    )
