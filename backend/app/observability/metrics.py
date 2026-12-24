"""Prometheus metrics registry and recording helpers (Phase 5 Story 2.2, ADR-012).

All Radio Atlas metrics live in a dedicated ``CollectorRegistry`` exposed on
``GET /metrics`` (API) and optionally on a local HTTP port in the ingestion
worker (``RADIO_ATLAS_WORKER_METRICS_PORT``).

Design rules:
- Low-cardinality labels only: HTTP routes use FastAPI route templates (never
  path parameters), and frontend RUM metrics validate against strict allowlists.
- Never raises into callers: metric failures are logged and swallowed so
  instrumentation can never break user traffic or ingestion.
- Never imports ``app.ai`` so the worker import boundary stays intact.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# Dedicated registry keeps unit tests isolated and avoids default GC/platform
# label noise when rendering deterministic scrapes.
METRICS_REGISTRY = CollectorRegistry()

HTTP_LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
INGESTION_BATCH_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0)
JOB_DURATION_BUCKETS = (0.1, 0.5, 1.0, 5.0, 15.0, 30.0, 60.0, 300.0, 900.0, 3600.0)
AI_LATENCY_BUCKETS = (0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 40.0, 60.0)
WEB_VITAL_MS_BUCKETS = (50.0, 100.0, 200.0, 500.0, 1000.0, 1800.0, 2500.0, 4000.0, 8000.0)
CLS_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0)
FPS_BUCKETS = (10.0, 20.0, 24.0, 30.0, 45.0, 55.0, 60.0, 90.0, 120.0)
FRONTEND_API_MS_BUCKETS = (25.0, 50.0, 100.0, 250.0, 500.0, 1000.0, 2500.0, 5000.0, 15000.0)

# --- API metrics -------------------------------------------------------------

HTTP_REQUESTS_TOTAL = Counter(
    "radio_atlas_http_requests_total",
    "Total HTTP requests handled by the Radio Atlas API.",
    labelnames=("method", "route", "status_class"),
    registry=METRICS_REGISTRY,
)

HTTP_ERRORS_TOTAL = Counter(
    "radio_atlas_http_errors_total",
    "Total HTTP 4xx and 5xx responses returned by the Radio Atlas API.",
    labelnames=("method", "route", "status_code"),
    registry=METRICS_REGISTRY,
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "radio_atlas_http_request_duration_seconds",
    "HTTP request duration in seconds by method and route template.",
    labelnames=("method", "route"),
    buckets=HTTP_LATENCY_BUCKETS,
    registry=METRICS_REGISTRY,
)

HTTP_REQUESTS_IN_FLIGHT = Gauge(
    "radio_atlas_http_requests_in_flight",
    "Number of HTTP requests currently being processed by the API.",
    labelnames=("method",),
    registry=METRICS_REGISTRY,
)

# --- Ingestion & scheduled job metrics ---------------------------------------

INGESTION_RECORDS_TOTAL = Counter(
    "radio_atlas_ingestion_records_total",
    "Observations processed by ingestion providers, labeled by outcome.",
    labelnames=("provider", "outcome"),
    registry=METRICS_REGISTRY,
)

INGESTION_BATCH_DURATION_SECONDS = Histogram(
    "radio_atlas_ingestion_batch_duration_seconds",
    "Duration in seconds to fetch or commit one ingestion batch.",
    labelnames=("provider",),
    buckets=INGESTION_BATCH_BUCKETS,
    registry=METRICS_REGISTRY,
)

STORAGE_GUARD_PAUSED = Gauge(
    "radio_atlas_storage_guard_paused",
    "1 when SpotStorageGuard is pausing raw spot writes due to database size, else 0.",
    registry=METRICS_REGISTRY,
)

JOB_RUNS_TOTAL = Counter(
    "radio_atlas_job_runs_total",
    "Total scheduled worker job executions by job, operation, and outcome.",
    labelnames=("job", "operation", "outcome"),
    registry=METRICS_REGISTRY,
)

JOB_DURATION_SECONDS = Histogram(
    "radio_atlas_job_duration_seconds",
    "Scheduled worker job execution duration in seconds.",
    labelnames=("job", "operation"),
    buckets=JOB_DURATION_BUCKETS,
    registry=METRICS_REGISTRY,
)

JOB_CONSECUTIVE_FAILURES = Gauge(
    "radio_atlas_job_consecutive_failures",
    "Current consecutive failure streak for each scheduled worker job.",
    labelnames=("job",),
    registry=METRICS_REGISTRY,
)

# --- AI usage & cost metrics -------------------------------------------------

AI_REQUESTS_TOTAL = Counter(
    "radio_atlas_ai_requests_total",
    "Total guarded AI completion requests by purpose, provider, model, and outcome.",
    labelnames=("purpose", "provider", "model", "outcome"),
    registry=METRICS_REGISTRY,
)

AI_TOKENS_TOTAL = Counter(
    "radio_atlas_ai_tokens_total",
    "Total LLM input and output tokens consumed.",
    labelnames=("purpose", "provider", "model", "direction"),
    registry=METRICS_REGISTRY,
)

AI_COST_USD_TOTAL = Counter(
    "radio_atlas_ai_cost_usd_total",
    "Cumulative settled LLM spend in USD.",
    labelnames=("purpose", "provider", "model"),
    registry=METRICS_REGISTRY,
)

AI_LATENCY_SECONDS = Histogram(
    "radio_atlas_ai_latency_seconds",
    "End-to-end guarded AI request latency in seconds.",
    labelnames=("purpose", "provider", "model"),
    buckets=AI_LATENCY_BUCKETS,
    registry=METRICS_REGISTRY,
)

AI_BUDGET_RATIO = Gauge(
    "radio_atlas_ai_budget_ratio",
    "Fraction of the daily UTC AI budget spent (0.0 to 1.0+).",
    labelnames=("provider",),
    registry=METRICS_REGISTRY,
)

# --- Frontend performance (RUM) metrics --------------------------------------

FrontendView = Literal["globe", "statistics", "forecasts", "other"]
WebVitalMsName = Literal["LCP", "INP", "FCP", "TTFB"]
FrontendApiGroup = Literal[
    "observations",
    "solar_conditions",
    "timeline",
    "replay",
    "statistics",
    "anomalies",
    "forecasts",
    "qso_stories",
    "sentinel",
    "other",
]

FRONTEND_WEB_VITAL_MS = Histogram(
    "radio_atlas_frontend_web_vital_ms",
    "Frontend Web Vitals timing measurements in milliseconds (LCP, INP, FCP, TTFB).",
    labelnames=("metric", "view"),
    buckets=WEB_VITAL_MS_BUCKETS,
    registry=METRICS_REGISTRY,
)

FRONTEND_CLS_SCORE = Histogram(
    "radio_atlas_frontend_cls_score",
    "Frontend Cumulative Layout Shift (CLS) scores by view.",
    labelnames=("view",),
    buckets=CLS_BUCKETS,
    registry=METRICS_REGISTRY,
)

FRONTEND_GLOBE_FPS = Histogram(
    "radio_atlas_frontend_globe_fps",
    "Sampled frontend rendering frame rate (FPS) by view.",
    labelnames=("view",),
    buckets=FPS_BUCKETS,
    registry=METRICS_REGISTRY,
)

FRONTEND_API_DURATION_MS = Histogram(
    "radio_atlas_frontend_api_duration_ms",
    "Client-observed API fetch latency in milliseconds by endpoint group and outcome.",
    labelnames=("endpoint_group", "outcome"),
    buckets=FRONTEND_API_MS_BUCKETS,
    registry=METRICS_REGISTRY,
)

FRONTEND_RUM_EVENTS_TOTAL = Counter(
    "radio_atlas_frontend_rum_events_total",
    "Total frontend performance beacons ingested.",
    labelnames=("kind", "view"),
    registry=METRICS_REGISTRY,
)

# --- Response caching metrics (Phase 5 Story 5.3) ----------------------------

CACHE_OPERATIONS_TOTAL = Counter(
    "radio_atlas_cache_operations_total",
    "Total response cache lookups and invalidations by namespace and outcome.",
    labelnames=("namespace", "outcome"),
    registry=METRICS_REGISTRY,
)


def record_cache_operation(
    namespace: str,
    outcome: Literal["hit", "miss", "bypass", "invalidate", "error"],
) -> None:
    """Record a cache lookup, invalidation, or backend error outcome."""

    CACHE_OPERATIONS_TOTAL.labels(namespace=namespace, outcome=outcome).inc()


def status_class_for(status_code: int) -> str:
    """Group HTTP status codes into low-cardinality classes (2xx, 4xx, 5xx)."""

    if 100 <= status_code < 600:
        return f"{status_code // 100}xx"
    return "other"


def record_http_request(
    *,
    method: str,
    route: str,
    status_code: int,
    duration_seconds: float,
) -> None:
    """Record latency, request count, and error count for one HTTP request."""

    norm_method = method.upper()
    status_class = status_class_for(status_code)
    HTTP_REQUESTS_TOTAL.labels(method=norm_method, route=route, status_class=status_class).inc()
    HTTP_REQUEST_DURATION_SECONDS.labels(method=norm_method, route=route).observe(
        max(duration_seconds, 0.0)
    )
    if status_code >= 400:
        HTTP_ERRORS_TOTAL.labels(
            method=norm_method, route=route, status_code=str(status_code)
        ).inc()


def record_ingestion_batch(
    *,
    provider: str,
    outcome: Literal["persisted", "dropped_storage_guard", "failed"],
    record_count: int,
    duration_seconds: float,
) -> None:
    """Record throughput and duration for an ingestion fetch or commit batch."""

    if record_count > 0:
        INGESTION_RECORDS_TOTAL.labels(provider=provider, outcome=outcome).inc(record_count)
    elif outcome == "failed":
        INGESTION_RECORDS_TOTAL.labels(provider=provider, outcome=outcome).inc(1)
    INGESTION_BATCH_DURATION_SECONDS.labels(provider=provider).observe(max(duration_seconds, 0.0))


def set_storage_guard_paused(paused: bool) -> None:
    """Update the SpotStorageGuard pause gauge."""

    STORAGE_GUARD_PAUSED.set(1.0 if paused else 0.0)


def record_job_run(
    *,
    job: str,
    operation: str,
    outcome: Literal["completed", "completed_with_warnings", "failed"],
    duration_seconds: float,
    consecutive_failures: int,
) -> None:
    """Record scheduled worker job outcome, duration, and consecutive failure streak."""

    JOB_RUNS_TOTAL.labels(job=job, operation=operation, outcome=outcome).inc()
    JOB_DURATION_SECONDS.labels(job=job, operation=operation).observe(max(duration_seconds, 0.0))
    JOB_CONSECUTIVE_FAILURES.labels(job=job).set(max(consecutive_failures, 0))


def record_ai_request(
    *,
    purpose: str,
    provider: str,
    model: str,
    outcome: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: Decimal,
    duration_seconds: float,
) -> None:
    """Record AI request outcome, token consumption, USD cost, and latency."""

    AI_REQUESTS_TOTAL.labels(purpose=purpose, provider=provider, model=model, outcome=outcome).inc()
    if input_tokens > 0:
        AI_TOKENS_TOTAL.labels(
            purpose=purpose, provider=provider, model=model, direction="input"
        ).inc(input_tokens)
    if output_tokens > 0:
        AI_TOKENS_TOTAL.labels(
            purpose=purpose, provider=provider, model=model, direction="output"
        ).inc(output_tokens)
    if cost_usd > 0:
        AI_COST_USD_TOTAL.labels(purpose=purpose, provider=provider, model=model).inc(
            float(cost_usd)
        )
    AI_LATENCY_SECONDS.labels(purpose=purpose, provider=provider, model=model).observe(
        max(duration_seconds, 0.0)
    )


def set_ai_budget_ratio(*, provider: str, spent_usd: Decimal, budget_usd: Decimal) -> None:
    """Update the daily AI budget utilization ratio gauge."""

    ratio = float(spent_usd / budget_usd) if budget_usd > 0 else 0.0
    AI_BUDGET_RATIO.labels(provider=provider).set(max(ratio, 0.0))


@dataclass(frozen=True)
class FrontendMetricSample:
    """Validated frontend performance measurement ready for Prometheus recording."""

    kind: Literal["web_vital", "cls", "fps", "api_call"]
    view: FrontendView
    value: float
    metric_name: WebVitalMsName | None = None
    endpoint_group: FrontendApiGroup | None = None
    outcome: Literal["ok", "error"] | None = None


def record_frontend_sample(sample: FrontendMetricSample) -> None:
    """Record one validated frontend RUM sample into Prometheus histograms/counters."""

    FRONTEND_RUM_EVENTS_TOTAL.labels(kind=sample.kind, view=sample.view).inc()
    if sample.kind == "web_vital" and sample.metric_name is not None:
        FRONTEND_WEB_VITAL_MS.labels(metric=sample.metric_name, view=sample.view).observe(
            max(sample.value, 0.0)
        )
    elif sample.kind == "cls":
        FRONTEND_CLS_SCORE.labels(view=sample.view).observe(max(sample.value, 0.0))
    elif sample.kind == "fps":
        FRONTEND_GLOBE_FPS.labels(view=sample.view).observe(max(sample.value, 0.0))
    elif sample.kind == "api_call":
        FRONTEND_API_DURATION_MS.labels(
            endpoint_group=sample.endpoint_group or "other",
            outcome=sample.outcome or "ok",
        ).observe(max(sample.value, 0.0))


def render_prometheus_metrics() -> tuple[bytes, str]:
    """Serialize all Radio Atlas metrics in Prometheus text exposition format."""

    return generate_latest(METRICS_REGISTRY), CONTENT_TYPE_LATEST


def registered_metric_names() -> frozenset[str]:
    """Return the canonical base names of all registered Radio Atlas Prometheus metrics."""

    names: set[str] = set()
    for collector in METRICS_REGISTRY.collect():
        names.add(collector.name)
    return frozenset(names)
