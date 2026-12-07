"""Structured logs for AI calls (Phase 4 Story 10.1)."""

import logging
from decimal import Decimal
from typing import Any

import pytest

from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.guard import GuardPolicy
from app.ai.guard.limits import RateLimits
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.contracts import ProviderUnavailableError
from app.logging.logger import JsonFormatter
from tests.unit.ai.guard.test_guard import DAY, STORY, Harness, answer, request, unavailable

HASH = "ab" * 32


def summaries(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "operation", None) == "ai_request"]


def fields(record: logging.LogRecord) -> dict[str, Any]:
    keys = (
        "outcome", "purpose", "template", "template_hash", "provider", "model", "attempts",
        "input_tokens", "output_tokens", "cost_usd", "latency_ms", "provider_latency_ms",
        "checks", "follow_up", "regeneration",
    )  # fmt: skip
    return {key: getattr(record, key) for key in keys}


def templated() -> Any:
    return request(template="qso_story@1", template_hash=HASH)


async def test_a_completed_call_logs_one_summary(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    harness = Harness([answer()])

    def story_contract(response: object) -> None:
        return None

    await harness.complete(request=templated(), checks=[story_contract])

    [record] = summaries(caplog)
    assert record.levelno == logging.INFO
    assert record.getMessage() == "AI request completed"
    assert fields(record) == {
        "outcome": "completed",
        "purpose": "qso_story",
        "template": "qso_story@1",
        "template_hash": HASH,
        "provider": "paid",
        "model": "claude-haiku-5-5",
        "attempts": 1,
        "input_tokens": 2000,
        "output_tokens": 400,
        "cost_usd": "0.0004",
        "latency_ms": 0,
        "provider_latency_ms": 900,
        "checks": {
            "validate_output": "passed",
            "safety_check": "passed",
            "story_contract": "passed",
        },
        "follow_up": False,
        "regeneration": False,
    }


async def test_retries_add_up_tokens_cost_and_latency(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    harness = Harness([ProviderUnavailableError("overloaded", provider="paid"), answer()])

    await harness.complete(request=templated())

    [record] = summaries(caplog)
    summary = fields(record)
    assert summary["attempts"] == 2
    # One backoff of a second, at full jitter.
    assert summary["latency_ms"] == 1000
    assert summary["input_tokens"] == 2000
    # Every attempt is logged on its own too, with the template.
    attempts = [r for r in caplog.records if getattr(r, "operation", None) == "ai_call"]
    assert [r.outcome for r in attempts] == ["failed", "completed"]  # type: ignore[attr-defined]
    assert {r.template for r in attempts} == {"qso_story@1"}  # type: ignore[attr-defined]


async def test_safety_rejections_are_logged_with_the_check(
    caplog: pytest.LogCaptureFixture,
) -> None:
    harness = Harness([answer("See https://example.com for more.")])

    await unavailable(harness, request=templated())

    [record] = summaries(caplog)
    assert record.levelno == logging.WARNING
    summary = fields(record)
    assert summary["outcome"] == "output_rejected"
    assert summary["checks"] == {"validate_output": "passed", "safety_check": "contains a link"}
    # Tokens were used and paid for even though the answer was rejected.
    assert summary["input_tokens"] == 2000 and summary["cost_usd"] != "0"


async def test_validation_failures_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    harness = Harness([answer(stop_reason="max_tokens")])

    await unavailable(harness)

    [record] = summaries(caplog)
    assert fields(record)["checks"] == {"validate_output": "the answer was cut off at max_tokens"}


async def test_a_spent_budget_is_an_error(caplog: pytest.LogCaptureFixture) -> None:
    ledger = MemorySpendLedger()
    ledger.days[DAY] = Decimal("1.9999")
    harness = Harness([answer()], ledger=ledger)

    await unavailable(harness)

    [record] = summaries(caplog)
    assert record.levelno == logging.ERROR
    summary = fields(record)
    assert summary["outcome"] == "budget_exhausted"
    assert (summary["attempts"], summary["input_tokens"], summary["cost_usd"]) == (1, 0, "0")


async def test_rate_limited_calls_never_reach_the_model(
    caplog: pytest.LogCaptureFixture,
) -> None:
    harness = Harness([answer(), answer()], policy=GuardPolicy(limits=RateLimits(visitor_calls=1)))
    await harness.complete()

    await unavailable(harness)

    record = summaries(caplog)[-1]
    assert fields(record)["outcome"] == "rate_limited"
    assert fields(record)["attempts"] == 0


async def test_follow_ups_and_regenerations_are_marked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    harness = Harness([answer(), answer()])

    await harness.complete(regeneration_of="story-key")
    await harness.complete(follow_up=True)

    first, second = (fields(r) for r in summaries(caplog))
    assert (first["regeneration"], first["follow_up"]) == (True, False)
    assert (second["regeneration"], second["follow_up"]) == (False, True)


async def test_logs_never_contain_the_prompt_or_the_answer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    harness = Harness([answer()])

    await harness.complete(request=templated())

    formatted = [JsonFormatter().format(record) for record in caplog.records]
    assert formatted
    for line in formatted:
        assert "Explain the 20m opening" not in line
        assert "evidence only" not in line
        assert STORY not in line


def test_rendered_prompts_name_their_template_without_changing_what_is_sent() -> None:
    library = PromptLibrary.load()
    template = library.get("qso_story@1")
    from tests.unit.ai.prompts.test_snapshots import VALUES

    rendered = library.render("qso_story", VALUES["qso_story"]())
    request_ = rendered.request

    assert request_.template == str(rendered.template)
    assert request_.template_hash == template.content_hash()
    stripped = request_.model_copy(update={"template": None, "template_hash": None})
    assert stripped.fingerprint() == request_.fingerprint()
