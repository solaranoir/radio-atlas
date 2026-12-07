"""Filling in a template (Phase 4 Story 3.2; rules in Prompt_Templates.md).

Rendering is a single pass and deterministic: the same template and values
always give the same ``CompletionRequest``, so its fingerprint can key the
recorded provider and story caching.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from html import escape

from app.ai.evidence.models import Evidence, EvidenceBundle, EvidenceMetric
from app.ai.prompts.models import PLACEHOLDER, PromptTemplate, TemplateRef, Variable
from app.ai.providers.contracts import CompletionRequest

MISSING = "(none)"


class PromptRenderError(ValueError):
    """The values don't fit the template. Raised before any model call."""


@dataclass(frozen=True)
class RenderedPrompt:
    request: CompletionRequest
    template: TemplateRef
    content_hash: str
    # Citation [n] in the prompt is evidence_ids[n - 1].
    evidence_ids: tuple[str, ...] = ()


def fence(name: str, text: str) -> str:
    """Outside text, escaped so it can't close the fence or open tags."""

    return f'<data name="{name}">{escape(text, quote=False)}</data>'


def format_number(value: float | int | Decimal) -> str:
    """Up to 6 significant digits, never in exponent form."""

    if isinstance(value, int):
        return str(value)
    return format(Decimal(f"{value:.6g}").normalize(), "f")


def format_datetime(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _timestamp(value: str) -> str | None:
    """An ISO 8601 time (``kp_latest_at``) in the same form as the windows."""

    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or "T" not in value:
        return None
    return format_datetime(parsed)


def _metric(metric: EvidenceMetric) -> str:
    value = metric.value
    if value is None:
        text = "unknown"
    elif isinstance(value, bool):
        text = str(value).lower()
    elif isinstance(value, str):
        text = _timestamp(value) or value
    else:
        text = format_number(value)
    if metric.unit:
        text += f" {metric.unit}"
    if metric.expected is not None:
        text += f" (expected {format_number(metric.expected)})"
    return f"{metric.name} {text}"


def _item(number: int, item: Evidence) -> str:
    return "\n".join(
        [
            f"[{number}] {item.statement}",
            f"    window: {format_datetime(item.window_start)} to "
            f"{format_datetime(item.window_end)}",
            f"    values: {'; '.join(_metric(metric) for metric in item.metrics)}",
            f"    confidence: {item.confidence.level}",
        ]
    )


def format_evidence(bundle: EvidenceBundle) -> str:
    """Numbered items in ranked order, then what could not be found, in one fence."""

    lines = [_item(number, item) for number, item in enumerate(bundle.items, start=1)]
    if not bundle.items:
        lines.append("No evidence was found.")
    if bundle.gaps:
        lines.append("Not found:")
        lines += [f"- {gap.kind}: {gap.reason}" for gap in bundle.gaps]
    return fence("evidence", "\n".join(lines))


def _render_value(name: str, variable: Variable, value: object) -> str:
    def wrong(expected: str) -> PromptRenderError:
        return PromptRenderError(f"{name} must be {expected}, got {type(value).__name__}")

    if variable.type in ("text", "data"):
        if not isinstance(value, str):
            raise wrong("a string")
        if variable.max_length is not None and len(value) > variable.max_length:
            raise PromptRenderError(
                f"{name} is {len(value)} characters; the limit is {variable.max_length}"
            )
        return value if variable.type == "text" else fence(name, value)
    if variable.type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise wrong("an integer")
        return str(value)
    if variable.type == "number":
        if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
            raise wrong("a number")
        return format_number(value)
    if variable.type == "datetime":
        if not isinstance(value, datetime):
            raise wrong("a datetime")
        if value.tzinfo is None:
            raise PromptRenderError(f"{name} must be timezone-aware")
        return format_datetime(value)
    if not isinstance(value, EvidenceBundle):
        raise wrong("an EvidenceBundle")
    return format_evidence(value)


def render(template: PromptTemplate, values: Mapping[str, object]) -> RenderedPrompt:
    unknown = sorted(set(values) - set(template.variables))
    if unknown:
        raise PromptRenderError(f"{template.ref} has no variables {', '.join(unknown)}")
    rendered: dict[str, str] = {}
    evidence_ids: tuple[str, ...] = ()
    for name, variable in template.variables.items():
        value = values.get(name)
        if value is None:
            if variable.required:
                raise PromptRenderError(f"{template.ref} needs {name}")
            rendered[name] = MISSING
            continue
        rendered[name] = _render_value(name, variable, value)
        if isinstance(value, EvidenceBundle):
            evidence_ids = tuple(item.id for item in value.items)

    def substitute(text: str) -> str:
        return PLACEHOLDER.sub(lambda match: rendered[match.group(1)], text)

    request = CompletionRequest(
        system=template.system.strip(),
        messages=[{"role": "user", "content": substitute(template.user).strip()}],
        max_tokens=template.model.max_tokens,
        stop_sequences=template.model.stop_sequences,
        model=template.model.model,
        json_schema=template.output.json_schema,
        purpose=template.purpose,
        template=str(template.ref),
        template_hash=template.content_hash(),
    )
    return RenderedPrompt(
        request=request,
        template=template.ref,
        content_hash=template.content_hash(),
        evidence_ids=evidence_ids,
    )
