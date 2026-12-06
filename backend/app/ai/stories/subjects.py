"""Identifying and describing the event a story is about (Phase 4 Story 4.2)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, time, timedelta

from app.ai.evidence.models import EvidenceSubject
from app.ai.evidence.retrieval import MAX_HOURLY_WINDOW
from app.analytics.anomalies.models import DimensionKey
from app.infrastructure.database.models import AnomalyEvent

# When a window's rollups are final (app/analytics/aggregation/scheduler.py):
# the hourly rollup runs 15 minutes past each hour, and the daily rollup at
# 02:00 UTC rebuilds the last two completed days. Each has margin added.
HOURLY_SETTLE = timedelta(hours=1, minutes=15)
DAILY_SETTLE = timedelta(days=1, hours=2, minutes=30)

_CALLSIGN = re.compile(r"[^A-Z0-9/]")


def subject_key(subject: EvidenceSubject) -> str:
    """The event's identity: same subject, same key, whenever it is asked for."""

    payload = subject.model_dump(mode="json", exclude_none=True)
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def subject_for_anomaly(event: AnomalyEvent) -> EvidenceSubject:
    """The subject for a stored anomaly: its bucket, and its band and mode or station."""

    dimension = DimensionKey.parse(event.dimension_type, event.dimension_key)
    scope: dict[str, str | None] = {}
    if dimension.dimension_type == "band":
        scope = {"band": dimension.primary, "mode": dimension.secondary}
    elif dimension.dimension_type == "station":
        scope = {"callsign": dimension.primary}
    return EvidenceSubject(
        type="anomaly",
        anomaly_id=event.id,
        start_time=event.bucket_start,
        end_time=event.bucket_end,
        **scope,
    )


def _ceil(moment: datetime, step: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=moment.tzinfo)
    periods = -(-(moment - epoch) // step)
    return epoch + periods * step


def settles_at(subject: EvidenceSubject) -> datetime:
    """When the rollups behind the subject's window stop changing."""

    if subject.end_time - subject.start_time <= MAX_HOURLY_WINDOW:
        return _ceil(subject.end_time, timedelta(hours=1)) + HOURLY_SETTLE
    return _ceil(subject.end_time, timedelta(days=1)) + DAILY_SETTLE


def _station(callsign: str) -> str:
    # Callsigns come from public reports; keep only what a callsign can contain.
    return _CALLSIGN.sub("", callsign.upper())[:16] or "an unnamed station"


def _window(start: datetime, end: datetime) -> str:
    # Subjects are in UTC (EvidenceSubject normalizes them).
    next_midnight = datetime.combine(start.date() + timedelta(days=1), time(), start.tzinfo)
    if end <= next_midnight:
        return f"{start:%Y-%m-%d %H:%M} to {end:%H:%M} UTC"
    return f"{start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC"


def describe_subject(subject: EvidenceSubject) -> str:
    """One line for the prompt.

    For example: ``20m FT8 activity anomaly, 2026-11-20 14:00 to 15:00 UTC``.
    """

    scope = " ".join(part for part in (subject.band, subject.mode) if part)
    if subject.type == "anomaly":
        what = f"{scope} activity anomaly" if scope else "Activity anomaly"
    elif subject.type == "path":
        sender = _station(subject.sender or "")
        receiver = _station(subject.receiver or "")
        what = f"Signals from {sender} heard by {receiver}"
        if scope:
            what += f" on {scope}"
    elif subject.callsign:
        what = f"Activity of {_station(subject.callsign)}"
        if scope:
            what += f" on {scope}"
    else:
        what = f"{scope} activity" if scope else "Band activity"
    return f"{what}, {_window(subject.start_time, subject.end_time)}"
