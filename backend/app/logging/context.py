"""Context propagation for structured logs across async tasks and threads.

Middleware binds ``request_id`` (and route metadata when useful); scheduled
worker jobs bind ``operation``, ``job`` and ``run_id``. ``JsonFormatter`` reads
the active context automatically so every log line emitted inside a request or
job is correlated without threading ids through every function signature.

When an OpenTelemetry span is active and valid, ``current_trace_context`` also
exposes W3C hex ``trace_id`` and ``span_id`` for log-trace correlation
(Phase 5 Story 2.3).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any

from opentelemetry import trace

_LOG_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar(
    "radio_atlas_log_context", default=None
)


def get_log_context() -> dict[str, Any]:
    """Return a shallow copy of the bound log context fields."""

    current = _LOG_CONTEXT.get()
    return dict(current) if current else {}


def bind_log_context(**fields: Any) -> Token[dict[str, Any] | None]:
    """Bind fields into the current execution context and return a reset token."""

    current = get_log_context()
    for key, value in fields.items():
        if value is not None:
            current[key] = value
    return _LOG_CONTEXT.set(current)


def reset_log_context(token: Token[dict[str, Any] | None]) -> None:
    """Restore the log context to its state before ``bind_log_context``."""

    _LOG_CONTEXT.reset(token)


def clear_log_context() -> None:
    """Clear all bound log context fields in the current execution context."""

    _LOG_CONTEXT.set(None)


@contextmanager
def log_context(**fields: Any) -> Iterator[None]:
    """Temporarily bind structured fields to every log emitted in this block."""

    token = bind_log_context(**fields)
    try:
        yield
    finally:
        reset_log_context(token)


def current_trace_context() -> dict[str, str]:
    """Return ``trace_id`` and ``span_id`` if an OpenTelemetry span is active."""

    span = trace.get_current_span()
    span_context = span.get_span_context()
    if not span_context.is_valid:
        return {}
    return {
        "trace_id": format(span_context.trace_id, "032x"),
        "span_id": format(span_context.span_id, "016x"),
    }
