"""Baseline and anomaly storage: replace-per-version/window, plus coverage reads."""

import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, insert, select
from sqlalchemy.orm import Session

from app.analytics.aggregation.persistence import MAX_BIND_PARAMETERS
from app.analytics.anomalies.models import AnomalyCandidate, BaselineSnapshot
from app.infrastructure.database.models import AnomalyBaseline, AnomalyEvent

CoverageKey = tuple[str, str, str, str]  # dimension_type, resolution, metric, quality


def _row(snapshot: BaselineSnapshot) -> dict[str, Any]:
    return {
        "baseline_version": snapshot.baseline_version,
        "dimension_type": snapshot.dimension.dimension_type,
        "dimension_key": snapshot.dimension.serialize(),
        "metric": snapshot.metric,
        "resolution": snapshot.resolution,
        "slot": snapshot.slot,
        "as_of": snapshot.as_of,
        "method": snapshot.method.value,
        "quality": snapshot.quality.value,
        "sample_count": snapshot.sample_count,
        "transform": snapshot.transform,
        "center": snapshot.center,
        "scale": snapshot.scale,
        "mad": snapshot.mad,
        "expected_value": snapshot.expected_value,
        "cohort_start": snapshot.cohort_start,
        "cohort_end": snapshot.cohort_end,
    }


def _chunks(rows: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    per_statement = max(MAX_BIND_PARAMETERS // max(len(rows[0]), 1), 1)
    for start in range(0, len(rows), per_statement):
        yield rows[start : start + per_statement]


def replace_baselines(
    session: Session,
    *,
    baseline_version: str,
    snapshots: Sequence[BaselineSnapshot],
) -> None:
    """Make ``snapshots`` the complete stored set for ``baseline_version``.

    Delete-then-insert in the caller's transaction: readers see either the
    previous set or the new one, and dimensions that dropped out (for example
    a station no longer in the top N) disappear instead of going stale.
    """

    if any(s.baseline_version != baseline_version for s in snapshots):
        raise ValueError("All snapshots must belong to the version being replaced")

    session.execute(
        delete(AnomalyBaseline).where(AnomalyBaseline.baseline_version == baseline_version)
    )
    rows = [_row(snapshot) for snapshot in snapshots]
    if rows:
        for chunk in _chunks(rows):
            session.execute(insert(AnomalyBaseline), chunk)


def prune_other_versions(session: Session, *, keep_version: str) -> int:
    """Delete snapshots from superseded configurations; returns rows removed."""

    result = cast(
        CursorResult[Any],
        session.execute(
            delete(AnomalyBaseline).where(AnomalyBaseline.baseline_version != keep_version)
        ),
    )
    return result.rowcount


def load_coverage(session: Session, *, baseline_version: str) -> dict[CoverageKey, int]:
    """Stored snapshot counts by dimension type, resolution, metric and quality."""

    rows = session.execute(
        select(
            AnomalyBaseline.dimension_type,
            AnomalyBaseline.resolution,
            AnomalyBaseline.metric,
            AnomalyBaseline.quality,
            func.count(),
        )
        .where(AnomalyBaseline.baseline_version == baseline_version)
        .group_by(
            AnomalyBaseline.dimension_type,
            AnomalyBaseline.resolution,
            AnomalyBaseline.metric,
            AnomalyBaseline.quality,
        )
    )
    return {(d, r, m, q): count for d, r, m, q, count in rows}


# Fixed namespace so anomaly IDs are reproducible across machines and reruns.
ANOMALY_ID_NAMESPACE = uuid.UUID("5f2b7c1e-9a4d-4e3b-8c6f-2d1a0b9e7f35")


def anomaly_id(candidate: AnomalyCandidate) -> uuid.UUID:
    name = "|".join(
        (
            candidate.detector_version,
            candidate.dimension.dimension_type,
            candidate.dimension.serialize(),
            candidate.resolution,
            candidate.bucket_start.astimezone(UTC).isoformat(),
        )
    )
    return uuid.uuid5(ANOMALY_ID_NAMESPACE, name)


def _anomaly_row(candidate: AnomalyCandidate) -> dict[str, Any]:
    return {
        "id": anomaly_id(candidate),
        "bucket_start": candidate.bucket_start,
        "bucket_end": candidate.bucket_end,
        "resolution": candidate.resolution,
        "anomaly_type": candidate.anomaly_type.value,
        "subtype": candidate.subtype,
        "severity": candidate.severity.value,
        "score": candidate.score,
        "dimension_type": candidate.dimension.dimension_type,
        "dimension_key": candidate.dimension.serialize(),
        "primary_metric": candidate.primary_metric,
        "direction": candidate.direction.value,
        "robust_z": candidate.robust_z,
        "detector_version": candidate.detector_version,
        "baseline_version": candidate.baseline_version,
        "evidence": candidate.evidence,
    }


def replace_anomalies(
    session: Session,
    *,
    detector_version: str,
    resolution: str,
    start: datetime,
    end: datetime,
    radio_buckets: Sequence[datetime],
    candidates: Sequence[AnomalyCandidate],
) -> int:
    """Make ``candidates`` the stored events for what was actually scored.

    Solar events are replaced across the whole window [start, end). Radio
    events are replaced only in ``radio_buckets`` (buckets scored with
    baselines), so a run that lacked baselines never erases events an earlier
    run stored. Rescoring removes events late data no longer supports instead
    of leaving them behind. Returns the number of events removed.
    """

    covered = set(radio_buckets)
    for candidate in candidates:
        if candidate.detector_version != detector_version or candidate.resolution != resolution:
            raise ValueError("Candidates must match the version and resolution being replaced")
        if not start <= candidate.bucket_start < end:
            raise ValueError("Candidate bucket outside the replaced window")
        if candidate.dimension.dimension_type != "solar" and candidate.bucket_start not in covered:
            raise ValueError("Radio candidate in a bucket that was not scored")

    scope = (
        AnomalyEvent.detector_version == detector_version,
        AnomalyEvent.resolution == resolution,
    )
    removed = _rowcount(
        session.execute(
            delete(AnomalyEvent).where(
                *scope,
                AnomalyEvent.dimension_type == "solar",
                AnomalyEvent.bucket_start >= start,
                AnomalyEvent.bucket_start < end,
            )
        )
    )
    if covered:
        removed += _rowcount(
            session.execute(
                delete(AnomalyEvent).where(
                    *scope,
                    AnomalyEvent.dimension_type != "solar",
                    AnomalyEvent.bucket_start.in_(sorted(covered)),
                )
            )
        )
    rows = [_anomaly_row(candidate) for candidate in candidates]
    if rows:
        for chunk in _chunks(rows):
            session.execute(insert(AnomalyEvent), chunk)
    return removed


def _rowcount(result: object) -> int:
    return cast(CursorResult[Any], result).rowcount
