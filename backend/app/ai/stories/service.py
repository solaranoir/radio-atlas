"""Generating QSO Stories (Phase 4 Stories 4.2, 4.3). See docs/architecture/QSO_Story_Contract.md.

``QSOStoryService.story_for(subject, visitor=...)``:

1. Look up the newest settled story for the event, the selected template
   version and the model. A hit is served without touching the evidence
   tables or the model (ADR-011).
2. Otherwise build the evidence bundle, describe the event, and render the
   selected ``qso_story`` template.
3. Call the guarded model with the story contract as an output check; it
   enforces the budget, rate limits, retries and safety checks.
4. Resolve citations into a ``QSOStory`` and store it.

Concurrent requests for the same story wait for one generation instead of
each paying for their own. A regeneration always calls the model (and is
limited per event by the guard); the new story is served from then on.
Grounding (Story 4.3): every number, time and date in a new story must be in
the evidence it cites. An ungrounded story gets one revision, pointing out
what isn't in the evidence; if it is still ungrounded it is not stored.

Fallbacks (Story 4.3): an empty bundle never calls the model. When no new
story can be had (no evidence, budget spent, rate limited, provider down,
rejected or ungrounded output), the newest stored story for the event is
served, or failing that the evidence on its own, with a reason and a
message safe to show. Only ``SubjectNotFoundError`` (an unknown anomaly)
reaches the caller.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.evidence.ranking import build_bundle
from app.ai.evidence.retrieval import EvidenceRetriever
from app.ai.guard.errors import AIUnavailableError
from app.ai.guard.factory import get_guarded_model
from app.ai.guard.guard import GuardedModel
from app.ai.prompts.library import PromptLibrary, get_prompt_library
from app.ai.providers.contracts import CompletionResponse, Message
from app.ai.stories.grounding import ground, revision_request
from app.ai.stories.models import QSOStory, StoryOutput, StoryProvenance, build_story, story_check
from app.ai.stories.repository import DatabaseStoryRepository, StoryRepository
from app.ai.stories.subjects import describe_subject, settles_at, subject_key
from app.config import get_settings
from app.infrastructure.database.session import create_session
from app.logging.logger import get_logger

logger = get_logger(__name__)

PURPOSE = "qso_story"
DEFAULT_SETTLED_STORY_CACHE_SIZE = 256

BundleBuilder = Callable[[EvidenceSubject, datetime], EvidenceBundle]


StoryStatus = Literal[
    # A new story, generated for this request.
    "generated",
    # A stored story for this event, prompt version and model.
    "cached",
    # No new story could be had; the newest stored story for the event is
    # served instead, even if unsettled or from another prompt version.
    "previous",
    # No story at all: the evidence is shown on its own.
    "unavailable",
]

INSUFFICIENT_EVIDENCE = "There isn't enough recorded evidence to tell this event's story yet."
UNGROUNDED = "The generated story didn't match its evidence, so it isn't shown."


@dataclass(frozen=True)
class StoryResult:
    status: StoryStatus
    story: QSOStory | None = None
    # For "unavailable": the evidence, to show without a story (ADR-004's
    # Observed Evidence panel). None if it couldn't be built.
    evidence: EvidenceBundle | None = None
    # Why there is no new story: an AIUnavailableError reason,
    # "insufficient_evidence" or "ungrounded". None when generated or cached.
    reason: str | None = None
    # Safe to show visitors.
    message: str | None = None
    retry_after_seconds: float | None = None

    @property
    def cached(self) -> bool:
        return self.status == "cached"


class _NoStory(Exception):
    def __init__(
        self,
        reason: str,
        message: str,
        bundle: EvidenceBundle | None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.message = message
        self.bundle = bundle
        self.retry_after_seconds = retry_after_seconds


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class _Slot:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Requests holding or awaiting the lock.
    waiting: int = 0
    # Set when a generation fails; the requests already waiting share it.
    failure: StoryResult | None = None


class QSOStoryService:
    def __init__(
        self,
        *,
        model: GuardedModel,
        prompts: PromptLibrary,
        repository: StoryRepository,
        build_bundle: BundleBuilder,
        now: Callable[[], datetime] = _utcnow,
        settled_cache_size: int = 0,
    ) -> None:
        self._model = model
        self._prompts = prompts
        self._repository = repository
        self._build_bundle = build_bundle
        self._now = now
        self._settled_cache_size = max(0, settled_cache_size)
        self._settled_cache: OrderedDict[tuple[str, str, str], QSOStory] = OrderedDict()
        self._id_cache: OrderedDict[uuid.UUID, QSOStory] = OrderedDict()
        # One slot per story being generated: requests for it wait their turn.
        self._inflight: dict[tuple[str, str, str], _Slot] = {}

    def _get_cached_settled(self, slot: tuple[str, str, str]) -> QSOStory | None:
        if self._settled_cache_size <= 0:
            return None
        story = self._settled_cache.get(slot)
        if story is not None:
            self._settled_cache.move_to_end(slot)
        return story

    def _put_cached_settled(self, slot: tuple[str, str, str], story: QSOStory) -> None:
        if self._settled_cache_size <= 0:
            return
        self._settled_cache[slot] = story
        self._settled_cache.move_to_end(slot)
        while len(self._settled_cache) > self._settled_cache_size:
            self._settled_cache.popitem(last=False)
        self._id_cache[story.id] = story
        self._id_cache.move_to_end(story.id)
        while len(self._id_cache) > self._settled_cache_size:
            self._id_cache.popitem(last=False)

    def _evict_cached_settled(self, slot: tuple[str, str, str]) -> None:
        removed = self._settled_cache.pop(slot, None)
        if removed is not None:
            self._id_cache.pop(removed.id, None)

    def clear_cache(self) -> None:
        self._settled_cache.clear()
        self._id_cache.clear()

    async def story_for(
        self, subject: EvidenceSubject, *, visitor: str, regenerate: bool = False
    ) -> StoryResult:
        template = self._prompts.for_purpose(PURPOSE)
        template_ref = str(template.ref)
        model = template.model.model or self._model.provider.default_model
        key = subject_key(subject)
        slot = (key, template_ref, model)

        shared = self._inflight.setdefault(slot, _Slot())
        shared.waiting += 1
        try:
            async with shared.lock:
                if regenerate:
                    self._evict_cached_settled(slot)
                else:
                    mem_cached = self._get_cached_settled(slot)
                    if mem_cached is not None:
                        return StoryResult("cached", mem_cached)
                    cached = await self._repository.latest(key, template_ref, model)
                    if cached is not None:
                        self._put_cached_settled(slot, cached)
                        return StoryResult("cached", cached)
                if shared.failure is not None:
                    # A request just before this one failed (a slow or broken
                    # provider): share its fallback rather than queueing for
                    # another full attempt each (Story 10.3).
                    return shared.failure
                try:
                    story = await self._generate(
                        subject, key, model=model, visitor=visitor, regenerate=regenerate
                    )
                except _NoStory as missing:
                    shared.failure = await self._fallback(key, missing)
                    return shared.failure
                return StoryResult("generated", story)
        finally:
            shared.waiting -= 1
            if shared.waiting == 0:
                del self._inflight[slot]

    async def _fallback(self, key: str, missing: _NoStory) -> StoryResult:
        previous = await self._repository.latest_any(key)
        logger.warning(
            "QSO story not generated",
            extra={
                "operation": "qso_story",
                "reason": missing.reason,
                "fallback": "previous" if previous else "evidence",
            },
        )
        return StoryResult(
            "previous" if previous else "unavailable",
            story=previous,
            evidence=None if previous else missing.bundle,
            reason=missing.reason,
            message=missing.message,
            retry_after_seconds=missing.retry_after_seconds,
        )

    async def get(self, story_id: uuid.UUID) -> QSOStory | None:
        if self._settled_cache_size > 0:
            cached = self._id_cache.get(story_id)
            if cached is not None:
                self._id_cache.move_to_end(story_id)
                return cached
        return await self._repository.get(story_id)

    async def _generate(
        self, subject: EvidenceSubject, key: str, *, model: str, visitor: str, regenerate: bool
    ) -> QSOStory:
        built_at = self._now()
        bundle = await asyncio.to_thread(self._build_bundle, subject, built_at)
        if not bundle.items:
            # Nothing to cite: don't pay for a story that can only say so.
            raise _NoStory("insufficient_evidence", INSUFFICIENT_EVIDENCE, bundle)
        rendered = self._prompts.render(
            PURPOSE, {"subject": describe_subject(subject), "evidence": bundle}
        )
        request = rendered.request
        checks = [story_check(bundle)]
        responses: list[CompletionResponse] = []
        try:
            responses.append(
                await self._model.complete(
                    request,
                    visitor=visitor,
                    regeneration_of=key if regenerate else None,
                    checks=checks,
                )
            )
            output = StoryOutput.parse(responses[-1].text)
            grounding = ground(output, bundle)
            if not grounding.grounded:
                # One revision, pointing out what isn't in the evidence.
                logger.info(
                    "QSO story revision requested",
                    extra={"operation": "qso_story", "problems": grounding.problems},
                )
                revision = request.model_copy(
                    update={
                        "messages": (
                            *request.messages,
                            Message(role="assistant", content=responses[-1].text),
                            Message(role="user", content=revision_request(grounding)),
                        )
                    }
                )
                responses.append(
                    await self._model.complete(
                        revision, visitor=visitor, checks=checks, follow_up=True
                    )
                )
                output = StoryOutput.parse(responses[-1].text)
                grounding = ground(output, bundle)
        except AIUnavailableError as error:
            raise _NoStory(
                error.reason, error.user_message, bundle, error.retry_after_seconds
            ) from error
        if not grounding.grounded:
            logger.warning(
                "QSO story ungrounded after revision",
                extra={"operation": "qso_story", "problems": grounding.problems},
            )
            raise _NoStory("ungrounded", UNGROUNDED, bundle)

        story = build_story(
            output,
            bundle,
            evidence_ids=rendered.evidence_ids,
            sentence_citations=grounding.sentence_citations(),
            provenance=StoryProvenance(
                template=str(rendered.template),
                template_hash=rendered.content_hash,
                bundle_fingerprint=bundle.fingerprint(),
                provider=responses[-1].provider,
                # The model asked for, which is what stories are looked up by.
                model=model,
                request_id=responses[-1].request_id,
                # Every call this story took, including a revision.
                input_tokens=sum(response.usage.input_tokens for response in responses),
                output_tokens=sum(response.usage.output_tokens for response in responses),
                generated_at=self._now(),
            ),
        )
        settled = bundle.built_at >= settles_at(subject)
        await self._repository.save(story, subject_key=key, settled=settled)
        if settled:
            self._put_cached_settled((key, str(rendered.template), model), story)
        logger.info(
            "QSO story generated",
            extra={
                "operation": "qso_story",
                "story_id": str(story.id),
                "template": story.provenance.template,
                "evidence_items": len(bundle.items),
                "settled": settled,
                "regenerated": regenerate,
                "revised": len(responses) > 1,
            },
        )
        return story


def build_evidence(subject: EvidenceSubject, built_at: datetime) -> EvidenceBundle:
    """The evidence bundle for a subject, from the database (Epic 1)."""

    with create_session() as session:
        retrieval = EvidenceRetriever(session).retrieve(subject)
    return build_bundle(retrieval, built_at=built_at)


@lru_cache
def get_story_service() -> QSOStoryService:
    """One service per process: the guard's rate limits are counted in it."""

    return QSOStoryService(
        model=get_guarded_model(get_settings()),
        prompts=get_prompt_library(),
        repository=DatabaseStoryRepository(create_session),
        build_bundle=build_evidence,
        settled_cache_size=DEFAULT_SETTLED_STORY_CACHE_SIZE,
    )
