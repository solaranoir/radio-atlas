"""Where generated stories are kept (Phase 4 Story 4.2).

Stories are kept permanently and served instead of calling the model again
(ADR-011). Each story's evidence bundle is stored once per fingerprint in
``evidence_bundles``, so regenerations of one event share it.
"""

from __future__ import annotations

import asyncio
import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai.evidence.models import EvidenceBundle
from app.ai.stories.models import QSOStory
from app.infrastructure.database.models import EvidenceBundleRecord, QSOStoryRecord


@dataclass(frozen=True)
class StoredStory:
    story: QSOStory
    subject_key: str
    settled: bool


class StoryRepository(ABC):
    @abstractmethod
    async def latest(self, subject_key: str, template: str, model: str) -> QSOStory | None:
        """The newest settled story for this event, template version and model."""

    @abstractmethod
    async def latest_any(self, subject_key: str) -> QSOStory | None:
        """The newest story for this event, settled or not, from any template or model."""

    @abstractmethod
    async def get(self, story_id: uuid.UUID) -> QSOStory | None: ...

    @abstractmethod
    async def save(self, story: QSOStory, *, subject_key: str, settled: bool) -> None: ...


class MemoryStoryRepository(StoryRepository):
    """For tests and development."""

    def __init__(self) -> None:
        self.stored: list[StoredStory] = []

    async def latest(self, subject_key: str, template: str, model: str) -> QSOStory | None:
        for stored in reversed(self.stored):
            provenance = stored.story.provenance
            if (
                stored.settled
                and stored.subject_key == subject_key
                and provenance.template == template
                and provenance.model == model
            ):
                return stored.story
        return None

    async def latest_any(self, subject_key: str) -> QSOStory | None:
        return next((s.story for s in reversed(self.stored) if s.subject_key == subject_key), None)

    async def get(self, story_id: uuid.UUID) -> QSOStory | None:
        return next((s.story for s in self.stored if s.story.id == story_id), None)

    async def save(self, story: QSOStory, *, subject_key: str, settled: bool) -> None:
        self.stored.append(StoredStory(story, subject_key, settled))


def _story_json(story: QSOStory) -> dict[str, Any]:
    return story.model_dump(mode="json", exclude={"evidence"})


def _from_records(story: dict[str, Any], bundle: dict[str, Any]) -> QSOStory:
    return QSOStory.model_validate({**story, "evidence": EvidenceBundle.model_validate(bundle)})


class DatabaseStoryRepository(StoryRepository):
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def latest(self, subject_key: str, template: str, model: str) -> QSOStory | None:
        return await asyncio.to_thread(self._latest, subject_key, template, model)

    async def latest_any(self, subject_key: str) -> QSOStory | None:
        return await asyncio.to_thread(self._latest_any, subject_key)

    async def get(self, story_id: uuid.UUID) -> QSOStory | None:
        return await asyncio.to_thread(self._get, story_id)

    async def save(self, story: QSOStory, *, subject_key: str, settled: bool) -> None:
        await asyncio.to_thread(self._save, story, subject_key, settled)

    def _select(self) -> Any:
        # Stories withdrawn after review are never served, reused or returned.
        return (
            select(QSOStoryRecord.story, EvidenceBundleRecord.bundle)
            .join(
                EvidenceBundleRecord,
                EvidenceBundleRecord.fingerprint == QSOStoryRecord.bundle_fingerprint,
            )
            .where(QSOStoryRecord.withdrawn_at.is_(None))
        )

    def _latest(self, subject_key: str, template: str, model: str) -> QSOStory | None:
        statement = (
            self._select()
            .where(
                QSOStoryRecord.subject_key == subject_key,
                QSOStoryRecord.template == template,
                QSOStoryRecord.model == model,
                QSOStoryRecord.settled,
            )
            .order_by(QSOStoryRecord.created_at.desc())
            .limit(1)
        )
        with self._session_factory() as session:
            row = session.execute(statement).first()
        return _from_records(row.story, row.bundle) if row else None

    def _latest_any(self, subject_key: str) -> QSOStory | None:
        statement = (
            self._select()
            .where(QSOStoryRecord.subject_key == subject_key)
            .order_by(QSOStoryRecord.created_at.desc())
            .limit(1)
        )
        with self._session_factory() as session:
            row = session.execute(statement).first()
        return _from_records(row.story, row.bundle) if row else None

    def _get(self, story_id: uuid.UUID) -> QSOStory | None:
        with self._session_factory() as session:
            row = session.execute(self._select().where(QSOStoryRecord.id == story_id)).first()
        return _from_records(row.story, row.bundle) if row else None

    def _save(self, story: QSOStory, subject_key: str, settled: bool) -> None:
        provenance = story.provenance
        with self._session_factory() as session, session.begin():
            session.execute(
                insert(EvidenceBundleRecord)
                .values(
                    fingerprint=provenance.bundle_fingerprint,
                    bundle=story.evidence.model_dump(mode="json"),
                )
                .on_conflict_do_nothing(index_elements=[EvidenceBundleRecord.fingerprint])
            )
            session.add(
                QSOStoryRecord(
                    id=story.id,
                    subject_key=subject_key,
                    template=provenance.template,
                    model=provenance.model,
                    bundle_fingerprint=provenance.bundle_fingerprint,
                    settled=settled,
                    story=_story_json(story),
                    created_at=provenance.generated_at,
                )
            )
