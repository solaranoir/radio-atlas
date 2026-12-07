"""QSOStoryService with a scripted model and in-memory storage: no database, no cost."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.guard import GuardedModel, GuardPolicy
from app.ai.guard.limits import RateLimits
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.mock import MockLLMProvider, estimate_input_tokens
from app.ai.stories.models import QSOStory
from app.ai.stories.repository import MemoryStoryRepository
from app.ai.stories.service import QSOStoryService, StoryResult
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


def story_of(result: StoryResult) -> QSOStory:
    assert result.story is not None, result
    return result.story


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
    story = story_of(result)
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
    assert story_of(second).headline == "Second look"


async def test_a_new_template_version_or_model_is_a_cache_miss() -> None:
    harness = Harness(story_json(), story_json())
    await harness.service.story_for(SUBJECT, visitor="v1")
    stored = harness.repository.stored[0]
    harness.repository.stored[0] = type(stored)(
        stored.story.model_copy(
            update={
                "provenance": stored.story.provenance.model_copy(update={"template": "qso_story@2"})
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
    assert story_of(regenerated).headline == "A fresh telling"
    assert after.cached and story_of(after).id == story_of(regenerated).id


async def test_regenerations_are_limited_per_event() -> None:
    harness = Harness(story_json(), story_json(), story_json(), limits=RateLimits(regenerations=1))
    first = await harness.service.story_for(SUBJECT, visitor="v1", regenerate=True)

    limited = await harness.service.story_for(SUBJECT, visitor="v2", regenerate=True)

    # The existing story is served instead.
    assert limited.status == "previous"
    assert limited.reason == "rate_limited"
    assert limited.story == first.story
    assert limited.message and limited.retry_after_seconds


async def test_concurrent_requests_share_one_generation() -> None:
    harness = Harness(story_json(), story_json())

    results = await asyncio.gather(
        *(harness.service.story_for(SUBJECT, visitor=f"v{n}") for n in range(5))
    )

    assert len(harness.provider.requests) == 1
    assert sum(not result.cached for result in results) == 1
    assert len({story_of(result).id for result in results}) == 1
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

    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert result.status == "unavailable" and result.story is None
    assert result.reason == "output_rejected"
    assert result.evidence is not None and len(result.evidence.items) == 2
    assert harness.repository.stored == []


async def test_a_failed_generation_leaves_no_lock_behind() -> None:
    harness = Harness("not json")

    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert result.status == "unavailable"
    assert harness.service._inflight == {}


async def test_stories_can_be_fetched_by_id() -> None:
    harness = Harness(story_json())
    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert await harness.service.get(story_of(result).id) == result.story


def test_subject_fixture_is_the_window_used_by_the_evidence() -> None:
    assert (SUBJECT.start_time, SUBJECT.end_time) == (START, END)
    assert SETTLED.tzinfo is UTC


# Grounding and fallbacks (Story 4.3)

UNGROUNDED = story_json(
    sections=[
        {"kind": "observation", "text": "20m FT8 had about 40,000 reports.", "citations": [1]},
        {"kind": "explanation", "text": "Kp reached 7 at 14:40 UTC.", "citations": [2]},
        {"kind": "context", "text": "The Kp index measures disturbance.", "citations": []},
    ]
)


async def test_stored_stories_tag_each_sentence_with_its_evidence() -> None:
    harness = Harness(story_json())

    story = (await harness.service.story_for(SUBJECT, visitor="v1")).story
    assert story is not None

    first, second = (item.id for item in story.evidence.items)
    explanation = story.section("explanation")
    assert [s.text for s in explanation.sentences] == [
        "Kp reached 7 at 14:40 UTC.",
        "A storm this strong likely changed paths.",
    ]
    assert explanation.sentences[0].citations == (second,)
    assert story.section("observation").sentences[0].citations == (first,)


async def test_an_ungrounded_story_gets_one_revision() -> None:
    harness = Harness(UNGROUNDED, story_json(), limits=RateLimits(visitor_calls=1))

    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert result.status == "generated"
    first, revision = harness.provider.requests
    assert [m.role for m in revision.messages] == ["user", "assistant", "user"]
    assert revision.messages[1].content == UNGROUNDED
    assert "observation: 40000 not in the evidence" in revision.messages[2].content
    assert revision.system == first.system and revision.json_schema == first.json_schema
    story = story_of(result)
    assert story is not None
    # Both calls' usage is recorded, and the revision didn't use the visitor's one call.
    assert story.provenance.input_tokens == sum(
        estimate_input_tokens(request) for request in harness.provider.requests
    )


async def test_still_ungrounded_after_revision_is_not_stored() -> None:
    harness = Harness(UNGROUNDED, UNGROUNDED)

    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert result.status == "unavailable"
    assert result.reason == "ungrounded"
    assert result.message == "The generated story didn't match its evidence, so it isn't shown."
    assert len(harness.provider.requests) == 2
    assert harness.repository.stored == []


async def test_an_empty_bundle_never_calls_the_model() -> None:
    harness = Harness(story_json())
    harness._build = lambda subject, built_at: bundle([], subject=subject, built_at=built_at)  # type: ignore[method-assign]
    harness.service._build_bundle = harness._build

    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert result.status == "unavailable"
    assert result.reason == "insufficient_evidence"
    assert result.evidence is not None and result.evidence.items == ()
    assert harness.provider.requests == []


async def test_a_spent_budget_serves_the_previous_story() -> None:
    harness = Harness(story_json(), now=END + timedelta(minutes=30))
    unsettled = await harness.service.story_for(SUBJECT, visitor="v1")
    harness.service._model.policy = harness.service._model.policy.__class__(
        daily_budget_usd=Decimal(0)
    )
    paid = MockLLMProvider([story_json()], name="paid", model="claude-haiku-5-5")
    harness.service._model.provider = paid

    result = await harness.service.story_for(SUBJECT, visitor="v1")

    assert result.status == "previous"
    assert result.reason == "budget_exhausted"
    assert result.story == unsettled.story
    assert result.message is not None and "00:00 UTC" in result.message
    assert paid.requests == []


async def test_requests_waiting_on_a_failed_generation_share_its_fallback() -> None:
    """With the provider down, waiters don't each queue for another full attempt."""

    harness = Harness("not json", story_json())

    results = await asyncio.gather(
        *(harness.service.story_for(SUBJECT, visitor=f"v{n}") for n in range(5))
    )

    assert len(harness.provider.requests) == 1
    assert {result.status for result in results} == {"unavailable"}
    assert harness.service._inflight == {}
    # Once they're served, the next request tries again.
    later = await harness.service.story_for(SUBJECT, visitor="v9")
    assert later.status == "generated"
