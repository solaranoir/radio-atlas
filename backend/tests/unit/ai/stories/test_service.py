"""QSOStoryService with a scripted model and in-memory storage: no database, no cost."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.errors import AIUnavailableError
from app.ai.guard.guard import GuardedModel, GuardPolicy
from app.ai.guard.limits import RateLimits
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.mock import MockLLMProvider
from app.ai.stories.repository import MemoryStoryRepository
from app.ai.stories.service import QSOStoryService
from app.ai.stories.subjects import subject_key
from tests.unit.ai.evidence.test_evidence_models import (
    END,
    START,
    band_evidence,
    bundle,
    solar_evidence,
)
from tests.unit.ai.stories.test_story_contract import output

SETTLED = END + timedelta(hours=3)
SUBJECT = bundle([]).subject


def story_json(**overrides: Any) -> str:
    return json.dumps(output(**overrides))


class Harness:
    def __init__(self, *responses: str, now: datetime = SETTLED, **policy: Any) -> None:
        self.provider = MockLLMProvider(list(responses))
        self.repository = MemoryStoryRepository()
        self.built: list[tuple[EvidenceSubject, datetime]] = []
        self.now = now
        self.service = QSOStoryService(
            model=GuardedModel(
                self.provider,
                MemorySpendLedger(),
                GuardPolicy(**policy),
                sleep=self._no_sleep,
            ),
            prompts=PromptLibrary.load(),
            repository=self.repository,
            build_bundle=self._build,
            now=lambda: self.now,
        )

    @staticmethod
    async def _no_sleep(_: float) -> None:
        return None

    def _build(self, subject: EvidenceSubject, built_at: datetime) -> EvidenceBundle:
        self.built.append((subject, built_at))
        return bundle([band_evidence(), solar_evidence()], subject=subject, built_at=built_at)


async def test_a_story_is_generated_from_its_evidence_and_stored() -> None:
    harness = Harness(story_json())

    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert not result.cached
    story = result.story
    assert story.subject == SUBJECT
    assert story.headline == output()["headline"]
    assert story.provenance.template == "qso_story@1"
    assert story.provenance.model == "mock-model"
    assert story.provenance.bundle_fingerprint == story.evidence.fingerprint()
    assert story.evidence.built_at == SETTLED
    [stored] = harness.repository.stored
    assert stored.story == story and stored.settled
    assert stored.subject_key == subject_key(SUBJECT)


async def test_the_prompt_describes_the_event_and_numbers_the_evidence() -> None:
    harness = Harness(story_json())

    await harness.service.story_for(SUBJECT, visitor="v1")

    [request] = harness.provider.requests
    content = request.messages[0].content
    assert content.startswith("Event: 20m FT8 activity anomaly, 2026-11-20 14:00 to 15:00 UTC")
    assert "[1] 20m FT8 had 41,230 reports" in content
    assert request.purpose == "qso_story"
    assert request.json_schema is not None


async def test_a_stored_story_is_served_without_evidence_or_model() -> None:
    harness = Harness(story_json())
    first = await harness.service.story_for(SUBJECT, visitor="v1")

    second = await harness.service.story_for(SUBJECT, visitor="v2")

    assert second.cached and second.story == first.story
    assert len(harness.built) == 1
    assert len(harness.provider.requests) == 1


async def test_unsettled_stories_are_stored_but_not_reused() -> None:
    harness = Harness(
        story_json(), story_json(headline="Second look"), now=END + timedelta(minutes=30)
    )

    first = await harness.service.story_for(SUBJECT, visitor="v1")
    second = await harness.service.story_for(SUBJECT, visitor="v1")

    assert not first.cached and not second.cached
    assert [stored.settled for stored in harness.repository.stored] == [False, False]
    assert second.story.headline == "Second look"


async def test_a_new_template_version_or_model_is_a_cache_miss() -> None:
    harness = Harness(story_json(), story_json())
    await harness.service.story_for(SUBJECT, visitor="v1")
    stored = harness.repository.stored[0]
    harness.repository.stored[0] = type(stored)(
        stored.story.model_copy(
            update={
                "provenance": stored.story.provenance.model_copy(update={"template": "qso_story@0"})
            }
        ),
        stored.subject_key,
        stored.settled,
    )

    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert not result.cached


async def test_a_regeneration_calls_the_model_and_is_served_from_then_on() -> None:
    harness = Harness(story_json(), story_json(headline="A fresh telling"))
    await harness.service.story_for(SUBJECT, visitor="v1")

    regenerated = await harness.service.story_for(SUBJECT, visitor="v1", regenerate=True)
    after = await harness.service.story_for(SUBJECT, visitor="v2")

    assert not regenerated.cached
    assert regenerated.story.headline == "A fresh telling"
    assert after.cached and after.story.id == regenerated.story.id


async def test_regenerations_are_limited_per_event() -> None:
    harness = Harness(story_json(), story_json(), story_json(), limits=RateLimits(regenerations=1))
    await harness.service.story_for(SUBJECT, visitor="v1", regenerate=True)

    with pytest.raises(AIUnavailableError) as raised:
        await harness.service.story_for(SUBJECT, visitor="v2", regenerate=True)

    assert raised.value.reason == "rate_limited"


async def test_concurrent_requests_share_one_generation() -> None:
    harness = Harness(story_json(), story_json())

    results = await asyncio.gather(
        *(harness.service.story_for(SUBJECT, visitor=f"v{n}") for n in range(5))
    )

    assert len(harness.provider.requests) == 1
    assert sum(not result.cached for result in results) == 1
    assert len({result.story.id for result in results}) == 1
    assert harness.service._inflight == {}


async def test_different_events_are_generated_separately() -> None:
    harness = Harness(story_json(), story_json())
    other = SUBJECT.model_copy(update={"band": "40m"})

    await harness.service.story_for(SUBJECT, visitor="v1")
    result = await harness.service.story_for(other, visitor="v1")

    assert not result.cached
    assert len(harness.repository.stored) == 2


async def test_a_story_that_breaks_the_contract_is_not_stored() -> None:
    harness = Harness(story_json(headline=""))

    with pytest.raises(AIUnavailableError) as raised:
        await harness.service.story_for(SUBJECT, visitor="v1")

    assert raised.value.reason == "output_rejected"
    assert "headline is empty" in raised.value.detail
    assert harness.repository.stored == []


async def test_a_failed_generation_leaves_no_lock_behind() -> None:
    harness = Harness("not json")

    with pytest.raises(AIUnavailableError):
        await harness.service.story_for(SUBJECT, visitor="v1")

    assert harness.service._inflight == {}


async def test_stories_can_be_fetched_by_id() -> None:
    harness = Harness(story_json())
    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert await harness.service.get(result.story.id) == result.story


def test_subject_fixture_is_the_window_used_by_the_evidence() -> None:
    assert (SUBJECT.start_time, SUBJECT.end_time) == (START, END)
    assert SETTLED.tzinfo is UTC
