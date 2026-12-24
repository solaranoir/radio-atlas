"""Pure stage-event mappers converting Radio Atlas pipeline events to Sentinel contracts.

All mappers are deterministic, side-effect free, and accept injectable UTC clocks.
NOAA freshness always evaluates observation/generation time (``SolarObservation.observed_at``),
never future forecast target timestamps such as ``aurora``'s ``data["forecast_at"]``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import cast

from sentinel import (
    Availability,
    Freshness,
    FreshnessPolicy,
    HeartbeatPolicy,
    InstrumentHealth,
    Integrity,
    IntegrityEvidence,
    PipelineStage,
    ReasonCode,
    UtcClock,
    compose_instrument_health,
    ensure_utc,
    evaluate_freshness,
    evaluate_integrity,
    utc_now,
)

from app.domain import SolarObservation

SENTINEL_POLICY_VERSION = "2026.1"

NOAA_SOURCE = "noaa_swpc"
PSK_SOURCE = "psk_reporter"
ATLAS_SOURCE = "radio_atlas"

PSK_INSTRUMENT_ID = "psk:mqtt_stream"
ROLLUP_INSTRUMENT_ID = "atlas:live_rollups"

NOAA_OBSERVATION_TYPE_TO_INSTRUMENT_ID: Mapping[str, str] = {
    "solar_wind": "noaa:solar_wind",
    "magnetic_field": "noaa:mag_field",
    "aurora": "noaa:aurora_forecast",
    "kp_index": "noaa:kp_index",
    "solar_flux": "noaa:solar_flux",
    "sunspot_number": "noaa:sunspot_number",
}

NOAA_FRESHNESS_POLICIES: Mapping[str, FreshnessPolicy] = {
    "noaa:solar_wind": FreshnessPolicy(
        max_age_seconds=1800.0,
        max_future_skew_seconds=5.0,
        policy_version=SENTINEL_POLICY_VERSION,
    ),
    "noaa:mag_field": FreshnessPolicy(
        max_age_seconds=1800.0,
        max_future_skew_seconds=5.0,
        policy_version=SENTINEL_POLICY_VERSION,
    ),
    "noaa:aurora_forecast": FreshnessPolicy(
        max_age_seconds=5400.0,
        max_future_skew_seconds=5.0,
        policy_version=SENTINEL_POLICY_VERSION,
    ),
    "noaa:kp_index": FreshnessPolicy(
        max_age_seconds=21600.0,
        max_future_skew_seconds=5.0,
        policy_version=SENTINEL_POLICY_VERSION,
    ),
    "noaa:solar_flux": FreshnessPolicy(
        max_age_seconds=172800.0,
        max_future_skew_seconds=5.0,
        policy_version=SENTINEL_POLICY_VERSION,
    ),
    "noaa:sunspot_number": FreshnessPolicy(
        max_age_seconds=172800.0,
        max_future_skew_seconds=5.0,
        policy_version=SENTINEL_POLICY_VERSION,
    ),
}

PSK_FRESHNESS_POLICY = FreshnessPolicy(
    max_age_seconds=300.0,
    max_future_skew_seconds=30.0,
    policy_version=SENTINEL_POLICY_VERSION,
)

DEFAULT_HEARTBEAT_POLICY = HeartbeatPolicy(
    max_heartbeat_age_seconds=180.0,
    max_future_skew_seconds=5.0,
    policy_version=SENTINEL_POLICY_VERSION,
)

INSTRUMENT_DISPLAY_NAMES: Mapping[str, str] = {
    "noaa:solar_wind": "NOAA SWPC Solar Wind",
    "noaa:mag_field": "NOAA SWPC Solar Magnetic Field",
    "noaa:aurora_forecast": "NOAA SWPC OVATION Aurora",
    "noaa:kp_index": "NOAA SWPC Planetary K-Index",
    "noaa:solar_flux": "NOAA SWPC F10.7 Solar Flux",
    "noaa:sunspot_number": "NOAA SWPC Sunspot Number",
    PSK_INSTRUMENT_ID: "PSK Reporter MQTT Stream",
    ROLLUP_INSTRUMENT_ID: "Radio Atlas Live Rollups",
}


def _now_utc(clock: UtcClock) -> datetime:
    return cast(datetime, ensure_utc(clock(), field_name="checked_at"))


def map_noaa_observations(
    observations: Sequence[SolarObservation],
    *,
    stage: PipelineStage = PipelineStage.COMMIT,
    attempts: int = 1,
    latency_ms: float | None = None,
    clock: UtcClock = utc_now,
) -> list[InstrumentHealth]:
    """Map normalized NOAA observations into per-subfeed ``InstrumentHealth`` records.

    Always evaluates ``SolarObservation.observed_at`` (never forecast target times).
    Sub-feeds absent from a successful poll report ``Freshness.UNKNOWN`` and
    ``Integrity.UNKNOWN`` rather than assuming healthy status.
    """
    checked_at = _now_utc(clock)
    latest_by_instrument: dict[str, datetime] = {}

    for obs in observations:
        instrument_id = NOAA_OBSERVATION_TYPE_TO_INSTRUMENT_ID.get(obs.observation_type)
        if instrument_id is None:
            continue
        obs_at = cast(datetime, ensure_utc(obs.observed_at, field_name="observed_at"))
        prev = latest_by_instrument.get(instrument_id)
        if prev is None or obs_at > prev:
            latest_by_instrument[instrument_id] = obs_at

    results: list[InstrumentHealth] = []
    for instrument_id, policy in NOAA_FRESHNESS_POLICIES.items():
        obs_at_opt = latest_by_instrument.get(instrument_id)
        freshness_eval = evaluate_freshness(obs_at_opt, policy, clock=lambda: checked_at)
        integrity_eval = evaluate_integrity(
            IntegrityEvidence(valid=True) if obs_at_opt is not None else None,
            policy_version=policy.policy_version,
            clock=lambda: checked_at,
        )
        results.append(
            compose_instrument_health(
                instrument_id=instrument_id,
                source=NOAA_SOURCE,
                stage=stage,
                availability=Availability.REACHABLE,
                checked_at=checked_at,
                freshness_eval=freshness_eval,
                integrity_eval=integrity_eval,
                last_observation_at=obs_at_opt,
                last_success_at=checked_at,
                attempts=attempts,
                latency_ms=latency_ms,
                detail=freshness_eval.detail,
                policy_version=policy.policy_version,
            )
        )

    return results


def map_noaa_failure(
    *,
    error: Exception | str,
    stage: PipelineStage = PipelineStage.CONNECTIVITY,
    attempts: int = 1,
    latency_ms: float | None = None,
    error_code: str = ReasonCode.FEED_UNAVAILABLE.value,
    clock: UtcClock = utc_now,
) -> list[InstrumentHealth]:
    """Map a NOAA ingestion failure across all six NOAA sub-feeds."""
    checked_at = _now_utc(clock)
    detail = str(error)
    results: list[InstrumentHealth] = []
    for instrument_id, policy in NOAA_FRESHNESS_POLICIES.items():
        freshness_eval = evaluate_freshness(None, policy, clock=lambda: checked_at)
        integrity_eval = evaluate_integrity(
            None,
            policy_version=policy.policy_version,
            clock=lambda: checked_at,
        )
        results.append(
            compose_instrument_health(
                instrument_id=instrument_id,
                source=NOAA_SOURCE,
                stage=stage,
                availability=Availability.UNAVAILABLE,
                checked_at=checked_at,
                freshness_eval=freshness_eval,
                integrity_eval=integrity_eval,
                last_observation_at=None,
                last_success_at=None,
                attempts=attempts,
                latency_ms=latency_ms,
                error_code=error_code,
                detail=detail,
                policy_version=policy.policy_version,
            )
        )
    return results


def map_psk_transport(
    *,
    connected: bool,
    last_observation_at: datetime | None = None,
    quiet_stream: bool = False,
    error: Exception | str | None = None,
    latency_ms: float | None = None,
    clock: UtcClock = utc_now,
) -> InstrumentHealth:
    """Map PSK Reporter MQTT transport state without conflating quiet bands with outages."""
    checked_at = _now_utc(clock)
    if not connected:
        freshness_eval = evaluate_freshness(
            last_observation_at,
            PSK_FRESHNESS_POLICY,
            clock=lambda: checked_at,
        )
        integrity_eval = evaluate_integrity(
            None,
            policy_version=SENTINEL_POLICY_VERSION,
            clock=lambda: checked_at,
        )
        return compose_instrument_health(
            instrument_id=PSK_INSTRUMENT_ID,
            source=PSK_SOURCE,
            stage=PipelineStage.TRANSPORT,
            availability=Availability.UNAVAILABLE,
            checked_at=checked_at,
            freshness_eval=freshness_eval,
            integrity_eval=integrity_eval,
            last_observation_at=last_observation_at,
            last_success_at=None,
            attempts=1,
            latency_ms=latency_ms,
            error_code=ReasonCode.FEED_UNAVAILABLE.value,
            detail=str(error) if error is not None else "MQTT transport disconnected",
            policy_version=SENTINEL_POLICY_VERSION,
        )

    freshness_eval = evaluate_freshness(
        last_observation_at,
        PSK_FRESHNESS_POLICY,
        clock=lambda: checked_at,
    )
    integrity_eval = evaluate_integrity(
        None,
        policy_version=SENTINEL_POLICY_VERSION,
        clock=lambda: checked_at,
    )
    reasons = list(
        dict.fromkeys(
            (
                *(
                    (freshness_eval.reason_code,)
                    if freshness_eval.reason_code != ReasonCode.OK.value
                    else ()
                ),
                *((ReasonCode.QUIET_STREAM.value,) if quiet_stream else ()),
                integrity_eval.reason_code,
            )
        )
    )
    return InstrumentHealth(
        instrument_id=PSK_INSTRUMENT_ID,
        source=PSK_SOURCE,
        stage=PipelineStage.TRANSPORT,
        checked_at=checked_at,
        last_observation_at=last_observation_at,
        last_success_at=checked_at,
        availability=Availability.REACHABLE,
        freshness=freshness_eval.status,
        integrity=integrity_eval.status,
        attempts=1,
        latency_ms=latency_ms,
        error_code=ReasonCode.QUIET_STREAM.value if quiet_stream else None,
        detail="MQTT connected; quiet band (no recent spots)" if quiet_stream else "MQTT connected",
        policy_version=SENTINEL_POLICY_VERSION,
        reasons=tuple(reasons),
    )


def map_psk_normalization(
    *,
    valid: bool,
    last_observation_at: datetime | None = None,
    rejected_count: int = 0,
    detail: str = "",
    clock: UtcClock = utc_now,
) -> InstrumentHealth:
    """Map PSK message normalization validity independently of transport reachability."""
    checked_at = _now_utc(clock)
    freshness_eval = evaluate_freshness(
        last_observation_at,
        PSK_FRESHNESS_POLICY,
        clock=lambda: checked_at,
    )
    integrity_eval = evaluate_integrity(
        IntegrityEvidence(
            valid=valid,
            reason_code=ReasonCode.OK.value if valid else ReasonCode.INVALID_PAYLOAD.value,
            detail=detail
            or (
                "normalization passed"
                if valid
                else f"normalization rejected {max(rejected_count, 1)} malformed message(s)"
            ),
        ),
        policy_version=SENTINEL_POLICY_VERSION,
        clock=lambda: checked_at,
    )
    return compose_instrument_health(
        instrument_id=PSK_INSTRUMENT_ID,
        source=PSK_SOURCE,
        stage=PipelineStage.NORMALIZATION,
        availability=Availability.REACHABLE,
        checked_at=checked_at,
        freshness_eval=freshness_eval,
        integrity_eval=integrity_eval,
        last_observation_at=last_observation_at,
        last_success_at=checked_at if valid else None,
        attempts=1,
        detail=integrity_eval.detail,
        policy_version=SENTINEL_POLICY_VERSION,
    )


def map_psk_commit(
    *,
    committed: bool,
    last_observation_at: datetime | None = None,
    batch_size: int = 0,
    latency_ms: float | None = None,
    error: Exception | str | None = None,
    clock: UtcClock = utc_now,
) -> InstrumentHealth:
    """Map a PSK spot-batch database commit outcome."""
    checked_at = _now_utc(clock)
    freshness_eval = evaluate_freshness(
        last_observation_at,
        PSK_FRESHNESS_POLICY,
        clock=lambda: checked_at,
    )
    if committed:
        integrity_eval = evaluate_integrity(
            IntegrityEvidence(valid=True),
            policy_version=SENTINEL_POLICY_VERSION,
            clock=lambda: checked_at,
        )
        return compose_instrument_health(
            instrument_id=PSK_INSTRUMENT_ID,
            source=PSK_SOURCE,
            stage=PipelineStage.COMMIT,
            availability=Availability.REACHABLE,
            checked_at=checked_at,
            freshness_eval=freshness_eval,
            integrity_eval=integrity_eval,
            last_observation_at=last_observation_at,
            last_success_at=checked_at,
            attempts=1,
            latency_ms=latency_ms,
            detail=f"committed {batch_size} spot(s)",
            policy_version=SENTINEL_POLICY_VERSION,
        )

    integrity_eval = evaluate_integrity(
        None,
        policy_version=SENTINEL_POLICY_VERSION,
        clock=lambda: checked_at,
    )
    return compose_instrument_health(
        instrument_id=PSK_INSTRUMENT_ID,
        source=PSK_SOURCE,
        stage=PipelineStage.COMMIT,
        availability=Availability.UNAVAILABLE,
        checked_at=checked_at,
        freshness_eval=freshness_eval,
        integrity_eval=integrity_eval,
        last_observation_at=last_observation_at,
        last_success_at=None,
        attempts=1,
        latency_ms=latency_ms,
        error_code=ReasonCode.FEED_UNAVAILABLE.value,
        detail=str(error) if error is not None else "spot batch commit failed",
        policy_version=SENTINEL_POLICY_VERSION,
    )


def map_storage_guard(
    *,
    paused: bool,
    database_gb: float | None = None,
    limit_gb: float | None = None,
    clock: UtcClock = utc_now,
) -> InstrumentHealth:
    """Map ``SpotStorageGuard`` state so dropped spot writes are visible independently."""
    checked_at = _now_utc(clock)
    size_note = (
        f" ({database_gb:.2f} / {limit_gb:.2f} GB)"
        if database_gb is not None and limit_gb is not None
        else ""
    )
    if paused:
        return InstrumentHealth(
            instrument_id=PSK_INSTRUMENT_ID,
            source=PSK_SOURCE,
            stage=PipelineStage.STORAGE_GUARD,
            checked_at=checked_at,
            last_observation_at=checked_at,
            last_success_at=None,
            availability=Availability.UNAVAILABLE,
            freshness=Freshness.CURRENT,
            integrity=Integrity.VALID,
            attempts=1,
            error_code=ReasonCode.STORAGE_GUARD_PAUSED.value,
            detail=f"storage guard paused spot writes{size_note}",
            policy_version=SENTINEL_POLICY_VERSION,
            reasons=(ReasonCode.STORAGE_GUARD_PAUSED.value,),
        )

    return InstrumentHealth(
        instrument_id=PSK_INSTRUMENT_ID,
        source=PSK_SOURCE,
        stage=PipelineStage.STORAGE_GUARD,
        checked_at=checked_at,
        last_observation_at=checked_at,
        last_success_at=checked_at,
        availability=Availability.REACHABLE,
        freshness=Freshness.CURRENT,
        integrity=Integrity.VALID,
        attempts=1,
        detail=f"storage guard allows spot writes{size_note}",
        policy_version=SENTINEL_POLICY_VERSION,
        reasons=(),
    )


def map_rollup_heartbeat(
    *,
    succeeded: bool,
    job_name: str,
    latency_ms: float | None = None,
    error: Exception | str | None = None,
    clock: UtcClock = utc_now,
) -> InstrumentHealth:
    """Map analytics rollup execution into an independent rollup stage heartbeat."""
    checked_at = _now_utc(clock)
    if succeeded:
        return InstrumentHealth(
            instrument_id=ROLLUP_INSTRUMENT_ID,
            source=ATLAS_SOURCE,
            stage=PipelineStage.ROLLUP,
            checked_at=checked_at,
            last_observation_at=checked_at,
            last_success_at=checked_at,
            availability=Availability.REACHABLE,
            freshness=Freshness.CURRENT,
            integrity=Integrity.VALID,
            attempts=1,
            latency_ms=latency_ms,
            detail=f"{job_name} completed",
            policy_version=SENTINEL_POLICY_VERSION,
            reasons=(),
        )

    return InstrumentHealth(
        instrument_id=ROLLUP_INSTRUMENT_ID,
        source=ATLAS_SOURCE,
        stage=PipelineStage.ROLLUP,
        checked_at=checked_at,
        last_observation_at=None,
        last_success_at=None,
        availability=Availability.UNAVAILABLE,
        freshness=Freshness.UNKNOWN,
        integrity=Integrity.UNKNOWN,
        attempts=1,
        latency_ms=latency_ms,
        error_code=ReasonCode.FEED_UNAVAILABLE.value,
        detail=f"{job_name} failed: {error}" if error is not None else f"{job_name} failed",
        policy_version=SENTINEL_POLICY_VERSION,
        reasons=(
            ReasonCode.FEED_UNAVAILABLE.value,
            ReasonCode.MISSING_OBSERVATION_TIME.value,
            ReasonCode.VALIDATION_ABSENT.value,
        ),
    )
