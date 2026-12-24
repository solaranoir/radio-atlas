"""PostgreSQL persistence repository for Sentinel health records (P2 ATLAS-103).

Callers own transaction boundaries (``session.commit()`` / ``session.rollback()``),
matching ``app/ingestion/persistence.py``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from sentinel import (
    Availability,
    Freshness,
    InstrumentHealth,
    Integrity,
    ensure_utc,
)
from sqlalchemy import case, delete, desc, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.infrastructure.database.models import (
    SentinelHealthCurrentRecord,
    SentinelHealthEventRecord,
    SentinelHealthHourlyRecord,
    SentinelInstrumentRecord,
)


def floor_to_utc_hour(timestamp: datetime) -> datetime:
    """Floor a timezone-aware timestamp to the start of its UTC hour."""
    ts_utc = cast(datetime, ensure_utc(timestamp, field_name="timestamp"))
    return ts_utc.replace(minute=0, second=0, microsecond=0)


def build_event_key(health: InstrumentHealth) -> str:
    """Build a deterministic SHA-256 idempotency key for a Sentinel snapshot."""
    parts = (
        health.instrument_id,
        str(health.stage),
        health.checked_at.astimezone(UTC).isoformat(),
        health.availability.value,
        health.freshness.value,
        health.integrity.value,
        health.error_code or "",
    )
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def is_non_nominal(health: InstrumentHealth) -> bool:
    """Return True when any health dimension indicates an outage, staleness, or error."""
    return (
        health.availability is not Availability.REACHABLE
        or health.freshness is Freshness.STALE
        or health.integrity is Integrity.INVALID
        or health.error_code is not None
    )


def _state_signature(
    availability: str,
    freshness: str,
    integrity: str,
    error_code: str | None,
) -> tuple[str, str, str, str | None]:
    return (availability, freshness, integrity, error_code)


def _record_to_instrument_health(row: SentinelHealthCurrentRecord) -> InstrumentHealth:
    return InstrumentHealth(
        instrument_id=row.instrument_id,
        source=row.source,
        stage=row.stage,
        checked_at=ensure_utc(row.checked_at, field_name="checked_at"),
        last_observation_at=(
            ensure_utc(row.last_observation_at, field_name="last_observation_at")
            if row.last_observation_at is not None
            else None
        ),
        last_success_at=(
            ensure_utc(row.last_success_at, field_name="last_success_at")
            if row.last_success_at is not None
            else None
        ),
        availability=Availability(row.availability),
        freshness=Freshness(row.freshness),
        integrity=Integrity(row.integrity),
        attempts=row.attempts,
        latency_ms=row.latency_ms,
        error_code=row.error_code,
        detail=row.detail,
        policy_version=row.policy_version,
        reasons=tuple(row.reasons),
    )


@dataclass(frozen=True, slots=True)
class RecordHealthOutcome:
    """Summary of what ``SentinelHealthRepository.record_health`` persisted."""

    current_updated: bool
    event_recorded: bool
    event_coalesced: bool
    duplicate_event: bool
    event_key: str


class SentinelHealthRepository:
    """Transactional persistence for current state, coalesced transitions, and hourly rollups."""

    def ensure_instrument(
        self,
        session: Session,
        health: InstrumentHealth,
        *,
        display_name: str | None = None,
    ) -> None:
        """Idempotently register an instrument before inserting health rows."""
        stmt = (
            insert(SentinelInstrumentRecord)
            .values(
                instrument_id=health.instrument_id,
                source=health.source,
                display_name=display_name or health.instrument_id,
                default_stage=str(health.stage),
            )
            .on_conflict_do_nothing(index_elements=["instrument_id"])
        )
        session.execute(stmt)

    def record_health(
        self,
        session: Session,
        health: InstrumentHealth,
        *,
        display_name: str | None = None,
        event_key: str | None = None,
    ) -> RecordHealthOutcome:
        """Persist a Sentinel snapshot into current state, transitions, and hourly aggregates.

        - Duplicate ``event_key`` calls short-circuit idempotently.
        - Older ``checked_at`` snapshots never overwrite a newer ``sentinel_health_current`` row.
        - Meaningful state transitions insert a transition event; repeated identical non-nominal
          states coalesce by incrementing ``occurrences`` on the latest matching event.
        """
        resolved_key = event_key or build_event_key(health)
        existing_event_id = session.scalar(
            select(SentinelHealthEventRecord.id).where(
                SentinelHealthEventRecord.event_key == resolved_key
            )
        )
        if existing_event_id is not None:
            return RecordHealthOutcome(
                current_updated=False,
                event_recorded=False,
                event_coalesced=False,
                duplicate_event=True,
                event_key=resolved_key,
            )

        self.ensure_instrument(session, health, display_name=display_name)
        stage_str = str(health.stage)
        existing_current = session.get(
            SentinelHealthCurrentRecord,
            (health.instrument_id, stage_str),
            populate_existing=True,
        )

        prev_sig = (
            _state_signature(
                existing_current.availability,
                existing_current.freshness,
                existing_current.integrity,
                existing_current.error_code,
            )
            if existing_current is not None
            else None
        )
        new_sig = _state_signature(
            health.availability.value,
            health.freshness.value,
            health.integrity.value,
            health.error_code,
        )

        current_updated = self._upsert_current(session, health, stage_str)
        event_recorded = False
        event_coalesced = False

        if current_updated:
            if prev_sig is None or prev_sig != new_sig:
                event_recorded = self._insert_event(
                    session,
                    health=health,
                    stage_str=stage_str,
                    event_key=resolved_key,
                    previous=existing_current,
                )
            elif is_non_nominal(health):
                coalesced = self._coalesce_latest_event(session, health, stage_str, new_sig)
                if coalesced:
                    event_coalesced = True
                else:
                    event_recorded = self._insert_event(
                        session,
                        health=health,
                        stage_str=stage_str,
                        event_key=resolved_key,
                        previous=existing_current,
                    )

        self._upsert_hourly(session, health, stage_str)

        return RecordHealthOutcome(
            current_updated=current_updated,
            event_recorded=event_recorded,
            event_coalesced=event_coalesced,
            duplicate_event=False,
            event_key=resolved_key,
        )

    def _upsert_current(
        self,
        session: Session,
        health: InstrumentHealth,
        stage_str: str,
    ) -> bool:
        insert_stmt = insert(SentinelHealthCurrentRecord).values(
            instrument_id=health.instrument_id,
            stage=stage_str,
            source=health.source,
            checked_at=health.checked_at,
            last_observation_at=health.last_observation_at,
            last_success_at=health.last_success_at,
            availability=health.availability.value,
            freshness=health.freshness.value,
            integrity=health.integrity.value,
            attempts=health.attempts,
            latency_ms=health.latency_ms,
            error_code=health.error_code,
            detail=health.detail,
            policy_version=health.policy_version,
            reasons=list(health.reasons),
            updated_at=health.checked_at,
        )
        upsert_stmt = insert_stmt.on_conflict_do_update(
            index_elements=["instrument_id", "stage"],
            set_={
                "source": insert_stmt.excluded.source,
                "checked_at": insert_stmt.excluded.checked_at,
                "last_observation_at": insert_stmt.excluded.last_observation_at,
                "last_success_at": insert_stmt.excluded.last_success_at,
                "availability": insert_stmt.excluded.availability,
                "freshness": insert_stmt.excluded.freshness,
                "integrity": insert_stmt.excluded.integrity,
                "attempts": insert_stmt.excluded.attempts,
                "latency_ms": insert_stmt.excluded.latency_ms,
                "error_code": insert_stmt.excluded.error_code,
                "detail": insert_stmt.excluded.detail,
                "policy_version": insert_stmt.excluded.policy_version,
                "reasons": insert_stmt.excluded.reasons,
                "updated_at": insert_stmt.excluded.updated_at,
            },
            where=SentinelHealthCurrentRecord.checked_at <= insert_stmt.excluded.checked_at,
        ).returning(SentinelHealthCurrentRecord.instrument_id)
        return session.scalar(upsert_stmt) is not None

    def _insert_event(
        self,
        session: Session,
        *,
        health: InstrumentHealth,
        stage_str: str,
        event_key: str,
        previous: SentinelHealthCurrentRecord | None,
    ) -> bool:
        stmt = (
            insert(SentinelHealthEventRecord)
            .values(
                event_key=event_key,
                instrument_id=health.instrument_id,
                source=health.source,
                stage=stage_str,
                checked_at=health.checked_at,
                last_observation_at=health.last_observation_at,
                availability=health.availability.value,
                freshness=health.freshness.value,
                integrity=health.integrity.value,
                previous_availability=previous.availability if previous is not None else None,
                previous_freshness=previous.freshness if previous is not None else None,
                previous_integrity=previous.integrity if previous is not None else None,
                error_code=health.error_code,
                detail=health.detail,
                policy_version=health.policy_version,
                reasons=list(health.reasons),
                occurrences=1,
                last_seen_at=health.checked_at,
            )
            .on_conflict_do_nothing(index_elements=["event_key"])
            .returning(SentinelHealthEventRecord.id)
        )
        return session.scalar(stmt) is not None

    def _coalesce_latest_event(
        self,
        session: Session,
        health: InstrumentHealth,
        stage_str: str,
        new_sig: tuple[str, str, str, str | None],
    ) -> bool:
        latest = session.scalar(
            select(SentinelHealthEventRecord)
            .where(
                SentinelHealthEventRecord.instrument_id == health.instrument_id,
                SentinelHealthEventRecord.stage == stage_str,
            )
            .order_by(
                desc(SentinelHealthEventRecord.checked_at),
                desc(SentinelHealthEventRecord.id),
            )
            .limit(1)
        )
        if latest is None:
            return False
        latest_sig = _state_signature(
            latest.availability,
            latest.freshness,
            latest.integrity,
            latest.error_code,
        )
        if latest_sig != new_sig:
            return False
        latest.occurrences += 1
        latest.last_seen_at = max(ensure_utc(latest.last_seen_at), health.checked_at)
        latest.detail = health.detail
        latest.reasons = list(health.reasons)
        session.flush()
        return True

    def _upsert_hourly(
        self,
        session: Session,
        health: InstrumentHealth,
        stage_str: str,
    ) -> None:
        bucket_start = floor_to_utc_hour(health.checked_at)
        insert_stmt = insert(SentinelHealthHourlyRecord).values(
            bucket_start=bucket_start,
            instrument_id=health.instrument_id,
            stage=stage_str,
            source=health.source,
            checks_total=1,
            reachable_count=1 if health.availability is Availability.REACHABLE else 0,
            unavailable_count=1 if health.availability is Availability.UNAVAILABLE else 0,
            unknown_availability_count=1 if health.availability is Availability.UNKNOWN else 0,
            current_freshness_count=1 if health.freshness is Freshness.CURRENT else 0,
            stale_freshness_count=1 if health.freshness is Freshness.STALE else 0,
            valid_integrity_count=1 if health.integrity is Integrity.VALID else 0,
            invalid_integrity_count=1 if health.integrity is Integrity.INVALID else 0,
            max_latency_ms=health.latency_ms,
            last_checked_at=health.checked_at,
            policy_version=health.policy_version,
        )
        max_latency_expr = case(
            (
                SentinelHealthHourlyRecord.max_latency_ms.is_(None),
                insert_stmt.excluded.max_latency_ms,
            ),
            (
                insert_stmt.excluded.max_latency_ms.is_(None),
                SentinelHealthHourlyRecord.max_latency_ms,
            ),
            else_=func.greatest(
                SentinelHealthHourlyRecord.max_latency_ms,
                insert_stmt.excluded.max_latency_ms,
            ),
        )
        upsert_stmt = insert_stmt.on_conflict_do_update(
            index_elements=["bucket_start", "instrument_id", "stage"],
            set_={
                "source": insert_stmt.excluded.source,
                "checks_total": (
                    SentinelHealthHourlyRecord.checks_total + insert_stmt.excluded.checks_total
                ),
                "reachable_count": (
                    SentinelHealthHourlyRecord.reachable_count
                    + insert_stmt.excluded.reachable_count
                ),
                "unavailable_count": (
                    SentinelHealthHourlyRecord.unavailable_count
                    + insert_stmt.excluded.unavailable_count
                ),
                "unknown_availability_count": (
                    SentinelHealthHourlyRecord.unknown_availability_count
                    + insert_stmt.excluded.unknown_availability_count
                ),
                "current_freshness_count": (
                    SentinelHealthHourlyRecord.current_freshness_count
                    + insert_stmt.excluded.current_freshness_count
                ),
                "stale_freshness_count": (
                    SentinelHealthHourlyRecord.stale_freshness_count
                    + insert_stmt.excluded.stale_freshness_count
                ),
                "valid_integrity_count": (
                    SentinelHealthHourlyRecord.valid_integrity_count
                    + insert_stmt.excluded.valid_integrity_count
                ),
                "invalid_integrity_count": (
                    SentinelHealthHourlyRecord.invalid_integrity_count
                    + insert_stmt.excluded.invalid_integrity_count
                ),
                "max_latency_ms": max_latency_expr,
                "last_checked_at": func.greatest(
                    SentinelHealthHourlyRecord.last_checked_at,
                    insert_stmt.excluded.last_checked_at,
                ),
                "policy_version": insert_stmt.excluded.policy_version,
            },
        )
        session.execute(upsert_stmt)

    def list_current(
        self,
        session: Session,
        *,
        source: str | None = None,
        stage: str | None = None,
    ) -> list[InstrumentHealth]:
        """Return latest persisted health snapshots ordered deterministically."""
        stmt = (
            select(SentinelHealthCurrentRecord)
            .execution_options(populate_existing=True)
            .order_by(
                SentinelHealthCurrentRecord.instrument_id,
                SentinelHealthCurrentRecord.stage,
            )
        )
        if source is not None:
            stmt = stmt.where(SentinelHealthCurrentRecord.source == source)
        if stage is not None:
            stmt = stmt.where(SentinelHealthCurrentRecord.stage == stage)
        rows = session.scalars(stmt).all()
        return [_record_to_instrument_health(row) for row in rows]

    def list_events(
        self,
        session: Session,
        *,
        instrument_id: str | None = None,
        source: str | None = None,
        stage: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        incidents_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SentinelHealthEventRecord]:
        """Return persisted transition events within half-open UTC ``[start, end)``."""
        stmt = select(SentinelHealthEventRecord).order_by(
            desc(SentinelHealthEventRecord.checked_at),
            desc(SentinelHealthEventRecord.id),
        )
        if instrument_id is not None:
            stmt = stmt.where(SentinelHealthEventRecord.instrument_id == instrument_id)
        if source is not None:
            stmt = stmt.where(SentinelHealthEventRecord.source == source)
        if stage is not None:
            stmt = stmt.where(SentinelHealthEventRecord.stage == stage)
        if incidents_only:
            stmt = stmt.where(
                (SentinelHealthEventRecord.availability != Availability.REACHABLE.value)
                | (SentinelHealthEventRecord.freshness == Freshness.STALE.value)
                | (SentinelHealthEventRecord.integrity == Integrity.INVALID.value)
                | (SentinelHealthEventRecord.error_code.is_not(None))
            )
        if start is not None:
            stmt = stmt.where(
                SentinelHealthEventRecord.checked_at >= ensure_utc(start, field_name="start")
            )
        if end is not None:
            stmt = stmt.where(
                SentinelHealthEventRecord.checked_at < ensure_utc(end, field_name="end")
            )
        stmt = stmt.limit(limit).offset(offset)
        return list(session.scalars(stmt).all())

    def list_hourly(
        self,
        session: Session,
        *,
        instrument_id: str,
        stage: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 168,
    ) -> list[SentinelHealthHourlyRecord]:
        """Return hourly aggregate rows for an instrument within half-open ``[start, end)``."""
        stmt = (
            select(SentinelHealthHourlyRecord)
            .execution_options(populate_existing=True)
            .where(SentinelHealthHourlyRecord.instrument_id == instrument_id)
            .order_by(SentinelHealthHourlyRecord.bucket_start, SentinelHealthHourlyRecord.stage)
        )
        if stage is not None:
            stmt = stmt.where(SentinelHealthHourlyRecord.stage == stage)
        if start is not None:
            stmt = stmt.where(
                SentinelHealthHourlyRecord.bucket_start >= ensure_utc(start, field_name="start")
            )
        if end is not None:
            stmt = stmt.where(
                SentinelHealthHourlyRecord.bucket_start < ensure_utc(end, field_name="end")
            )
        stmt = stmt.limit(limit)
        return list(session.scalars(stmt).all())

    def prune_events(self, session: Session, *, older_than: datetime) -> int:
        """Delete transition events whose ``last_seen_at`` is strictly earlier than cutoff."""
        cutoff = ensure_utc(older_than, field_name="older_than")
        stmt = (
            delete(SentinelHealthEventRecord)
            .where(SentinelHealthEventRecord.last_seen_at < cutoff)
            .returning(SentinelHealthEventRecord.id)
        )
        return len(session.scalars(stmt).all())
