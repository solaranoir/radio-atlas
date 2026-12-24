"""OpenTelemetry distributed tracing configuration and helpers (Phase 5 Story 2.3).

Design constraints (ADR-012):
- Uses ``opentelemetry-sdk`` + OTLP/HTTP exporter pinned alongside
  ``opentelemetry-api<1.46``.
- Propagates W3C ``traceparent`` / ``tracestate`` headers across service
  boundaries.
- Correlates traces automatically with Story 2.1 structured JSON logs (via
  ``app.logging.context.current_trace_context``) and Story 2.2 metrics.
- Export is opt-in via ``OTEL_EXPORTER_OTLP_ENDPOINT``: when tracing is enabled
  without an OTLP endpoint, spans still mint valid ``trace_id``/``span_id`` for
  log and header correlation with zero network calls.
- Never imports ``app.ai`` or FastAPI so the worker import boundary holds.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Span, SpanKind, Status, StatusCode, Tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

_PROPAGATOR = TraceContextTextMapPropagator()
_TRACER_PROVIDER: TracerProvider | None = None
_GLOBAL_PROVIDER_SET = False


def configure_tracing(
    *,
    service: str,
    env: str,
    enabled: bool = True,
    otlp_endpoint: str | None = None,
    sample_rate: float = 1.0,
    span_exporter: SpanExporter | None = None,
    force: bool = False,
) -> TracerProvider | None:
    """Configure the OpenTelemetry TracerProvider for a Radio Atlas service."""

    global _TRACER_PROVIDER, _GLOBAL_PROVIDER_SET

    if not enabled and span_exporter is None:
        if force:
            _TRACER_PROVIDER = None
        return None

    if _TRACER_PROVIDER is not None and not force:
        return _TRACER_PROVIDER

    clamped_rate = min(max(sample_rate, 0.0), 1.0)
    resource = Resource.create(
        {
            "service.name": service,
            "deployment.environment": env,
            "service.version": "0.1.0",
        }
    )
    provider = TracerProvider(
        resource=resource,
        sampler=ParentBased(TraceIdRatioBased(clamped_rate)),
    )

    if span_exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    elif otlp_endpoint:
        endpoint = otlp_endpoint.rstrip("/")
        if not endpoint.endswith("/v1/traces"):
            endpoint = f"{endpoint}/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))

    _TRACER_PROVIDER = provider
    if not _GLOBAL_PROVIDER_SET:
        trace.set_tracer_provider(provider)
        _GLOBAL_PROVIDER_SET = True
    return provider


def get_tracer(name: str = "radio_atlas") -> Tracer:
    """Return an OpenTelemetry tracer bound to the active Radio Atlas provider."""

    provider = _TRACER_PROVIDER or trace.get_tracer_provider()
    return provider.get_tracer(name)


def extract_trace_context(headers: Mapping[str, str]) -> Context:
    """Extract W3C traceparent/tracestate context from incoming HTTP headers."""

    carrier = {key.lower(): value for key, value in headers.items()}
    return _PROPAGATOR.extract(carrier=carrier)


def inject_trace_headers(headers: dict[str, str] | None = None) -> dict[str, str]:
    """Inject active W3C traceparent/tracestate headers into an outgoing carrier."""

    carrier: dict[str, str] = {} if headers is None else dict(headers)
    _PROPAGATOR.inject(carrier=carrier)
    return carrier


@contextmanager
def start_span(
    name: str,
    *,
    tracer_name: str = "radio_atlas",
    kind: SpanKind = SpanKind.INTERNAL,
    attributes: Mapping[str, Any] | None = None,
    context: Context | None = None,
) -> Iterator[Span]:
    """Start a span, attach scalar attributes, and record any unhandled exception."""

    tracer = get_tracer(tracer_name)
    with tracer.start_as_current_span(name, context=context, kind=kind) as span:
        if attributes:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(key, value)
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)[:250]))
            raise


def shutdown_tracing() -> None:
    """Flush and shut down the configured TracerProvider if active."""

    global _TRACER_PROVIDER
    if _TRACER_PROVIDER is not None:
        _TRACER_PROVIDER.shutdown()
        _TRACER_PROVIDER = None
