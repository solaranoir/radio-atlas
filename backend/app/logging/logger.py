"""Application-wide structured JSON logging with redaction and correlation.

Every service (``radio-atlas-api``, ``radio-atlas-ingestion``) emits one JSON
object per log record to stdout with a standardized envelope:

- ``timestamp`` (UTC ISO-8601)
- ``level`` (``DEBUG`` .. ``CRITICAL``)
- ``service`` (service identifier for centralized log aggregation)
- ``env`` (deployment environment, e.g. ``production`` or ``development``)
- ``logger`` (Python logger name)
- ``message`` (formatted message, scrubbed for credentials)

Context bound via ``app.logging.context.log_context`` (such as ``request_id``
and ``run_id``), active OpenTelemetry ``trace_id``/``span_id``, and explicit
``extra`` fields are merged into each payload with sensitive values redacted
per ``coding_standards.md`` §18.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from app.logging.context import current_trace_context, get_log_context

REDACTED = "[REDACTED]"

_STANDARD_LOG_RECORD_FIELDS = {
    "args",
    "asctime",
    "created",
    "exc_info",
    "exc_text",
    "filename",
    "funcName",
    "levelname",
    "levelno",
    "lineno",
    "module",
    "msecs",
    "message",
    "msg",
    "name",
    "pathname",
    "process",
    "processName",
    "relativeCreated",
    "stack_info",
    "taskName",
    "thread",
    "threadName",
}

# Safe telemetry counter names that contain "token" but hold integer counts,
# never credentials (used by AI usage and guard summary logs).
_SAFE_TOKEN_COUNT_KEYS = frozenset(
    {
        "input_tokens",
        "output_tokens",
        "max_tokens",
        "total_tokens",
        "token_count",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
    }
)

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "private_key",
    "access_key",
    "credential",
    "database_url",
    "dsn",
    "salt",
    "token",
)

# Scrub common inline secrets in free-text messages and tracebacks.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1" + REDACTED),
    (re.compile(r"(?i)(Basic\s+)[A-Za-z0-9+/=]{8,}"), r"\1" + REDACTED),
    (re.compile(r"\bsk-(?:ant|proj|live|test)-[A-Za-z0-9_-]{8,}\b"), REDACTED),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{12,}\b"), REDACTED),
    (
        re.compile(r"(?i)((?:postgres(?:ql)?(?:\+\w+)?|redis|amqps?|mqtts?)://[^:/\s]+:)[^@\s]+@"),
        r"\1" + REDACTED + "@",
    ),
)

_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def is_sensitive_key(key: str) -> bool:
    """Return True when ``key`` names a secret or credential field."""

    lowered = key.lower()
    if lowered in _SAFE_TOKEN_COUNT_KEYS:
        return False
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def redact_text(text: str) -> str:
    """Scrub credential patterns from a free-text string."""

    scrubbed = text
    for pattern, replacement in _SECRET_PATTERNS:
        scrubbed = pattern.sub(replacement, scrubbed)
    return scrubbed


def redact_value(value: Any, *, key: str | None = None) -> Any:
    """Recursively redact sensitive keys and credential patterns."""

    if key is not None and is_sensitive_key(key):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {str(k): redact_value(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    """Format log records as single-line standardized JSON."""

    def __init__(
        self,
        *,
        service: str | None = None,
        env: str | None = None,
    ) -> None:
        super().__init__()
        self.service = service or os.getenv("RADIO_ATLAS_SERVICE_NAME") or "radio-atlas"
        self.env = env or os.getenv("RADIO_ATLAS_ENV") or "development"

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": self.service,
            "env": self.env,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }

        snapshot = getattr(record, "_log_context", None)
        if isinstance(snapshot, Mapping):
            context_fields = snapshot
        else:
            context_fields = {**get_log_context(), **current_trace_context()}

        for key, value in context_fields.items():
            if key not in payload:
                payload[key] = redact_value(value, key=key)

        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_RECORD_FIELDS and not key.startswith("_"):
                payload[key] = redact_value(value, key=key)

        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))

        return json.dumps(payload, default=str)


_FACTORY_INSTALLED = False


def _install_context_record_factory() -> None:
    """Snapshot active log_context and OTel trace ids when a LogRecord is created.

    Stored under a private attribute (``_log_context``) so ``Logger.makeRecord``
    never raises ``KeyError`` when an explicit ``extra`` dict supplies the same
    key, while still preserving exact correlation across deferred formatters
    (e.g. ``QueueHandler``) and pytest's ``caplog`` fixture.
    """

    global _FACTORY_INSTALLED
    if _FACTORY_INSTALLED:
        return
    base_factory = logging.getLogRecordFactory()

    def _context_record_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = base_factory(*args, **kwargs)
        snapshot = {**get_log_context(), **current_trace_context()}
        if snapshot:
            record._log_context = snapshot
        return record

    logging.setLogRecordFactory(_context_record_factory)
    _FACTORY_INSTALLED = True


def _normalize_uvicorn_loggers() -> None:
    """Route uvicorn loggers through the root JSON handler to prevent mixed text output."""

    for name in _UVICORN_LOGGERS:
        uv_logger = logging.getLogger(name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True


def configure_logging(
    level: str | None = None,
    *,
    service: str | None = None,
    env: str | None = None,
    force: bool = False,
) -> None:
    """Configure application-wide structured JSON logging to stdout."""

    _install_context_record_factory()
    resolved_level = (level or os.getenv("RADIO_ATLAS_LOG_LEVEL") or "INFO").upper()
    formatter = JsonFormatter(service=service, env=env)
    root_logger = logging.getLogger()

    if root_logger.handlers and not force:
        # Preserve test/custom handlers; refresh formatter/level if ours is installed.
        for existing in root_logger.handlers:
            if isinstance(existing.formatter, JsonFormatter):
                existing.setFormatter(formatter)
                root_logger.setLevel(resolved_level)
        _normalize_uvicorn_loggers()
        return

    if force:
        root_logger.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger.addHandler(handler)
    root_logger.setLevel(resolved_level)
    _normalize_uvicorn_loggers()


def get_logger(name: str) -> logging.Logger:
    """Return an application logger."""

    return logging.getLogger(name)


_install_context_record_factory()
