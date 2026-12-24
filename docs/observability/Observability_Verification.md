# Observability Stack Verification & Failure-Injection Drill

Phase 5 Story 2.6 (#200; see [ADR-012](../adr/adr-012.md)). Documents the
automated verification suite and failure-injection drill confirming that Radio
Atlas logging, metrics, distributed tracing, dashboards, and alerting operate
reliably under load and fault conditions.

---

## 1. Automated Verification Matrix

| Story 2.6 Task | Automated Test / Script | What Is Verified |
| --- | --- | --- |
| Log aggregation under load | [`test_observability_stack.py::test_log_aggregation_under_concurrent_load`](../../backend/tests/unit/observability/test_observability_stack.py), `scripts.observability_drill` | 2,000 structured JSON log lines emitted concurrently across 20 async tasks with zero malformed JSON, zero cross-task `request_id` leakage, and 100% secret redaction |
| Trace propagation across services | [`test_observability_stack.py::test_trace_propagation_end_to_end_across_api_job_and_ai`](../../backend/tests/unit/observability/test_observability_stack.py), `scripts.observability_drill` | Incoming W3C `traceparent` propagates end-to-end across HTTP `SERVER` span → `job.*` span → `ai.complete` → `ai.provider.attempt` `CLIENT` span, echoes on response headers, and correlates with JSON log `trace_id`/`span_id` |
| Alert firing and delivery | [`test_observability_stack.py::test_alert_firing_and_real_http_webhook_delivery`](../../backend/tests/unit/observability/test_observability_stack.py), `scripts.observability_drill` | Alert rules fire on degraded API/ingestion/storage-guard/job/AI metrics, inhibit redundant warnings, and deliver real HTTP `firing` and `resolved` Alertmanager v4 webhook payloads to a live loopback receiver |
| Failure-injection drill | [`test_observability_stack.py::test_failure_injection_drill_preserves_graceful_degradation`](../../backend/tests/unit/observability/test_observability_stack.py), `scripts.observability_drill` | Injects PostgreSQL `QueryCanceled` timeouts (`503 query_timeout`), ingestion failures + `SpotStorageGuard` pause, AI provider outages + budget exhaustion, and an unreachable OTLP span exporter — verifying graceful degradation and complete telemetry capture |

---

## 2. Recorded Failure-Injection Drill Results (2026-12-24)

Executed via:

```sh
cd backend
RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test_placeholder@localhost:5432/radio_atlas_test \
  python -m scripts.observability_drill
```

| Drill Section | Outcome | Measured Result |
| --- | --- | --- |
| **Log aggregation under load** | PASS | 2,000 / 2,000 valid JSON records in **147.0 ms** (**13,605 records/s**); 100% redaction, 0 cross-task `request_id` leaks |
| **Trace propagation** | PASS | Single `trace_id` (`11112222333344445555666677778888`) verified across `GET /api/v1/drill-trace`, `job.drill.trace`, response `traceparent`, and correlated `job_started`/`job_completed`/`http_request` logs |
| **Alert firing & HTTP delivery** | PASS | 4 critical alerts fired (`RadioAtlasAPIErrorRateCritical`, `RadioAtlasSpotStorageGuardPaused`, `RadioAtlasJobConsecutiveFailuresCritical`, `RadioAtlasAIProviderDegradation`); both `firing` and `resolved` HTTP 200 webhooks delivered |
| **Exporter fault tolerance** | PASS | Broken `SpanExporter` raising `ConnectionError` logged an error internally while API `/health` still returned `200 OK` |

---

## 3. Running Live Against Docker Compose

To run the full local observability stack (Loki + Promtail + Prometheus +
Alertmanager + Tempo + Grafana):

```sh
OTEL_EXPORTER_OTLP_ENDPOINT=http://tempo:4318 \
  docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d
```

Then validate live endpoints:

- Grafana dashboards: `http://localhost:3000`
- Prometheus targets & alert rules: `http://localhost:9090/alerts`
- Alertmanager status: `http://localhost:9093`
- Loki readiness: `http://localhost:3100/ready`
- Tempo readiness: `http://localhost:3200/ready`
