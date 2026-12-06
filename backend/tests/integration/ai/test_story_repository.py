"""Stored QSO Stories on Postgres, and one generation against the real evidence tables."""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.evidence.models import EvidenceSubject
from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.guard import GuardedModel
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.mock import MockLLMProvider
from app.ai.stories.models import QSOStory
from app.ai.stories.repository import DatabaseStoryRepository
from app.ai.stories.service import QSOStoryService, build_evidence
from app.config import Settings
from app.infrastructure.database.models import EvidenceBundleRecord, QSOStoryRecord
from tests.unit.ai.stories.test_service import story_json
from tests.unit.ai.stories.test_story_contract import evidence, provenance, story

# A window far from any real data, so these tests never touch real stories.
FAR_START = datetime(1999, 1, 1, 12, tzinfo=UTC)


@pytest.fixture
def sessions() -> Iterator[Callable[[], Session]]:
    engine = create_engine(Settings().radio_atlas_database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def clean() -> None:
        with factory() as session, session.begin():
            fingerprints = session.scalars(
                select(QSOStoryRecord.bundle_fingerprint).where(
                    QSOStoryRecord.template.in_(["qso_story@1", "qso_story@0"]),
                    QSOStoryRecord.created_at < datetime(2000, 1, 1, tzinfo=UTC),
                )
            ).all()
            session.execute(
                delete(QSOStoryRecord).where(
                    QSOStoryRecord.created_at < datetime(2000, 1, 1, tzinfo=UTC)
                )
            )
            session.execute(
                delete(EvidenceBundleRecord).where(
                    EvidenceBundleRecord.fingerprint.in_(fingerprints)
                )
            )

    clean()
    yield factory
    clean()
    engine.dispose()


def old(offset: timedelta = timedelta()) -> datetime:
    """Times before 2000, which the fixture cleans up."""

    return datetime(1999, 6, 1, tzinfo=UTC) + offset


def stored_story(generated_at: datetime, **overrides: Any) -> QSOStory:
    bundle_ = evidence()
    built = story(bundle_, **overrides)
    return built.model_copy(update={"provenance": provenance(bundle_, generated_at=generated_at)})


async def test_save_latest_and_get(sessions: Callable[[], Session]) -> None:
    repository = DatabaseStoryRepository(sessions)
    first = stored_story(old())
    newer = stored_story(old(timedelta(hours=1)), headline="Newer")
    unsettled = stored_story(old(timedelta(hours=2)), headline="Not final")

    for item, settled in ((first, True), (newer, True), (unsettled, False)):
        await repository.save(item, subject_key="k" * 64, settled=settled)

    latest = await repository.latest("k" * 64, "qso_story@1", "claude-haiku-5-5")
    assert latest == newer
    assert await repository.get(first.id) == first
    assert await repository.get(unsettled.id) == unsettled
    assert await repository.latest("k" * 64, "qso_story@2", "claude-haiku-5-5") is None
    assert await repository.latest("k" * 64, "qso_story@1", "claude-sonnet-5-5") is None


async def test_bundles_are_stored_once(sessions: Callable[[], Session]) -> None:
    repository = DatabaseStoryRepository(sessions)
    one, two = stored_story(old()), stored_story(old(timedelta(minutes=5)))

    await repository.save(one, subject_key="k" * 64, settled=True)
    await repository.save(two, subject_key="k" * 64, settled=True)

    with sessions() as session:
        count = session.scalar(
            select(func.count())
            .select_from(EvidenceBundleRecord)
            .where(EvidenceBundleRecord.fingerprint == one.provenance.bundle_fingerprint)
        )
        record = session.get(QSOStoryRecord, one.id)
    assert count == 1
    assert record is not None and "evidence" not in record.story
    # The stored story without its bundle is small.
    assert len(json.dumps(record.story)) < 2_000


async def test_a_story_from_the_real_evidence_tables(sessions: Callable[[], Session]) -> None:
    """Empty tables give a bundle of gaps; the pipeline still runs end to end."""

    target = EvidenceSubject(
        type="window", start_time=FAR_START, end_time=FAR_START + timedelta(hours=1), band="20m"
    )
    thin = story_json(
        sections=[
            {"kind": "observation", "text": "No 20m reports were found.", "citations": []},
            {"kind": "explanation", "text": "The evidence cannot explain it.", "citations": []},
            {"kind": "context", "text": "Quiet hours happen.", "citations": []},
        ],
        confidence="low",
        enough_evidence=False,
    )
    repository = DatabaseStoryRepository(sessions)
    service = QSOStoryService(
        model=GuardedModel(MockLLMProvider([thin]), MemorySpendLedger()),
        prompts=PromptLibrary.load(),
        repository=repository,
        build_bundle=build_evidence,
        now=lambda: old(),
    )

    result = await service.story_for(target, visitor="v1")

    assert result.story.evidence.items == ()
    assert result.story.evidence.gaps
    assert await repository.get(result.story.id) == result.story
    assert (await service.story_for(target, visitor="v1")).cached
