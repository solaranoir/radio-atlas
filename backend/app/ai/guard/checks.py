"""Output validation and content safety for generated text (Story 2.3).

Stories are shown on a public site and built partly from public data (spot
comments, station names) that could carry injected instructions. So beyond
the model's own safety, text is rejected if it is incomplete or carries
things a propagation story never needs: links, markup, email addresses,
control characters. Rejected text is never shown or cached.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable
from typing import Any

from app.ai.providers.contracts import CompletionRequest, CompletionResponse

# Any check returns a reason to reject, or None.
OutputCheck = Callable[[CompletionResponse], str | None]

MAX_OUTPUT_CHARACTERS = 20_000

_LINK = re.compile(r"(?i)\b(?:https?://|ftp://|www\.)\S+|\b[\w-]+\.(?:com|net|org|io|ru|xyz)/\S*")
_MARKUP = re.compile(
    r"(?i)</?(?:script|iframe|img|a|style|object|embed|svg|form|div|span|p)\b[^>]*>|javascript:"
)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def validate_output(response: CompletionResponse, request: CompletionRequest) -> str | None:
    """Is the answer complete and in the requested shape?"""

    if response.refused:
        return "the model refused"
    if response.truncated:
        return "the answer was cut off at max_tokens"
    if not response.text.strip():
        return "the answer is empty"
    if len(response.text) > MAX_OUTPUT_CHARACTERS:
        return f"the answer is longer than {MAX_OUTPUT_CHARACTERS} characters"
    if request.json_schema is not None:
        return _check_json(response.text, request.json_schema)
    return None


def _check_json(text: str, schema: dict[str, Any]) -> str | None:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        return f"the answer is not valid JSON ({error.msg})"
    if schema.get("type") == "object":
        if not isinstance(value, dict):
            return "the answer is not a JSON object"
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            return f"the answer is missing {', '.join(sorted(missing))}"
    return None


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return []


def safety_check(response: CompletionResponse) -> str | None:
    """Content no story needs: links, markup, email addresses, control characters."""

    texts = [response.text]
    with contextlib.suppress(json.JSONDecodeError):
        texts += _strings(json.loads(response.text))
    for text in texts:
        for pattern, reason in (
            (_LINK, "contains a link"),
            (_MARKUP, "contains markup or script"),
            (_EMAIL, "contains an email address"),
            (_CONTROL, "contains control characters"),
        ):
            if pattern.search(text):
                return reason
    return None
