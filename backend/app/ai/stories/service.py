"""Generating QSO Stories (Phase 4 Story 4.2). See docs/architecture/QSO_Story_Contract.md.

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
Errors are left to the caller: ``SubjectNotFoundError`` for an unknown
anomaly, ``AIUnavailableError`` when no story can be generated (Story 4.3
adds fallbacks).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.evidence.ranking import build_bundle
from app.ai.evidence.retrieval import EvidenceRetriever
from app.ai.guard.factory import get_guarded_model
from app.ai.guard.guard import GuardedModel
from app.ai.prompts.library import PromptLibrary, get_prompt_library
from app.ai.stories.models import QSOStory, StoryOutput, StoryProvenance, build_story, story_check
from app.ai.stories.repository import DatabaseStoryRepository, StoryRepository
from app.ai.stories.subjects import describe_subject, settles_at, subject_key
from app.config import get_settings
from app.infrastructure.database.session import create_session
from app.logging.logger import get_logger

logger = get_logger(__name__)

PURPOSE = "qso_story"

BundleBuilder = Callable[[EvidenceSubject, datetime], EvidenceBundle]


@dataclass(frozen=True)
class StoryResult:
    story: QSOStory
    # Served from storage, without a model call.
    cached: bool


def _utcnow() -> datetime:
    return datetime.now(UTC)


class QSOStoryService:
    def __init__(
        self,
        *,
        model: GuardedModel,
        prompts: PromptLibrary,
        repository: StoryRepository,
        build_bundle: BundleBuilder,
        now: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._model = model
        self._prompts = prompts
        self._repository = repository
        self._build_bundle = build_bundle
        self._now = now
        # One lock per story being generated, with how many requests hold or await it.
        self._inflight: dict[tuple[str, str, str], tuple[asyncio.Lock, int]] = {}

    async def story_for(
        self, subject: EvidenceSubject, *, visitor: str, regenerate: bool = False
    ) -> StoryResult:
        template = self._prompts.for_purpose(PURPOSE)
        template_ref = str(template.ref)
        model = template.model.model or self._model.provider.default_model
        key = subject_key(subject)
        slot = (key, template_ref, model)

        lock, waiting = self._inflight.get(slot, (asyncio.Lock(), 0))
        self._inflight[slot] = (lock, waiting + 1)
        try:
            async with lock:
                if not regenerate:
                    cached = await self._repository.latest(key, template_ref, model)
                    if cached is not None:
                        return StoryResult(cached, cached=True)
                story = await self._generate(
                    subject, key, model=model, visitor=visitor, regenerate=regenerate
                )
                return StoryResult(story, cached=False)
        finally:
            lock, waiting = self._inflight[slot]
            if waiting == 1:
                del self._inflight[slot]
            else:
                self._inflight[slot] = (lock, waiting - 1)

    async def get(self, story_id: uuid.UUID) -> QSOStory | None:
        return await self._repository.get(story_id)

    async def _generate(
        self, subject: EvidenceSubject, key: str, *, model: str, visitor: str, regenerate: bool
    ) -> QSOStory:
        built_at = self._now()
        bundle = await asyncio.to_thread(self._build_bundle, subject, built_at)
        rendered = self._prompts.render(
            PURPOSE, {"subject": describe_subject(subject), "evidence": bundle}
        )
        response = await self._model.complete(
            rendered.request,
            visitor=visitor,
            regeneration_of=key if regenerate else None,
            checks=[story_check(bundle)],
        )
        story = build_story(
            StoryOutput.parse(response.text),
            bundle,
            evidence_ids=rendered.evidence_ids,
            provenance=StoryProvenance(
                template=str(rendered.template),
                template_hash=rendered.content_hash,
                bundle_fingerprint=bundle.fingerprint(),
                provider=response.provider,
                # The model asked for, which is what stories are looked up by.
                model=model,
                request_id=response.request_id,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                generated_at=self._now(),
            ),
        )
        settled = bundle.built_at >= settles_at(subject)
        await self._repository.save(story, subject_key=key, settled=settled)
        logger.info(
            "QSO story generated",
            extra={
                "operation": "qso_story",
                "story_id": str(story.id),
                "template": story.provenance.template,
                "evidence_items": len(bundle.items),
                "settled": settled,
                "regenerated": regenerate,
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
    )
