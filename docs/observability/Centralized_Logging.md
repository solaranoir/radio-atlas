# Centralized Logging

Phase 5 Story 2.1 (#195; see [ADR-012](../adr/adr-012.md)). All Radio Atlas
services emit standardized, secret-redacted, single-line JSON logs to `stdout`
so logs from the API, ingestion worker, and database are aggregated, retained
according to explicit policies, and searchable across services.

---

## 1. Standardized Log Format

Every Python log record is formatted by `JsonFormatter`
([`backend/app/logging/logger.py`](../../backend/app/logging/logger.py)) and
written to `stdout`. Third-party `uvicorn` loggers are normalized to use the
same formatter, and `backend/scripts/start-api.sh` runs `uvicorn --no-access-log`
so HTTP access logs emit exclusively through `request_id_middleware`.

### Envelope Fields (present on every record)

| Field | Type | Description |
| --- | --- | --- |
| `timestamp` | ISO-8601 UTC string | Event emission timestamp |
| `level` | string | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` |
| `service` | string | Service name: `radio-atlas-api` or `radio-atlas-ingestion` (override via `RADIO_ATLAS_SERVICE_NAME`) |
| `env` | string | Environment (`development`, `staging`, `production` via `RADIO_ATLAS_ENV`) |
| `logger` | string | Python module logger name |
| `message` | string | Human-readable message (credential-redacted) |

### Standard Correlation & Operational Fields

| Field | Source | Description |
| --- | --- | --- |
| `request_id` | `request_id_middleware` (`log_context`) | Correlates every log line emitted during an HTTP request; echoed in `X-Request-ID` |
| `run_id`, `job` | `job_run` (`log_context`) | Correlates start, nested helper logs, and completion/failure for scheduled worker jobs |
| `trace_id`, `span_id` | `current_trace_context()` | Automatically attached when an active OpenTelemetry span exists (Story 2.3) |
| `operation` | Subsystem extra / `log_context` | Logical domain (`http`, `aggregation`, `anomalies`, `retention`, `replay_cleanup`, `replay_monitoring`, `ai_request`, `ai_usage_alert`) |
| `event` | Subsystem extra | Machine-searchable event (`http_request`, `job_started`, `job_completed`, `job_failed`, `replay_health_degraded`, `replay_health_recovered`) |
| `duration_ms` | Middleware / `job_run` | Elapsed duration in milliseconds |
| `status_code`, `method`, `path`, `route` | `request_id_middleware` | Structured HTTP access telemetry (`/health` 2xx logs at `DEBUG` to avoid probe noise) |
| `alert` | Alerting loggers | Set on alert-worthy events (e.g. `usage_spike`) for extended retention and filtering |
| `exception` | `JsonFormatter` | Credential-redacted traceback when `exc_info` is logged |

### Sensitive-Data Redaction (`coding_standards.md` §18)

`JsonFormatter` automatically replaces values for sensitive field names
(`password`, `secret`, `token`, `api_key`, `authorization`, `cookie`,
`database_url`, `dsn`, `salt`, `private_key`, `credential`) with `[REDACTED]`
while preserving integer LLM token-count fields (`input_tokens`,
`output_tokens`, `max_tokens`). Inline credential patterns (`Bearer …`,
`Basic …`, `sk-ant-…`, GitHub tokens, and database URL passwords) are also
scrubbed from messages and tracebacks.

---

## 2. Centralized Logging Pipeline

### Local & Self-Hosted Stack (Loki + Promtail)

Run the observability overlay alongside the base Compose stack:

```sh
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d
```

- **Promtail** ([`infra/observability/promtail/promtail-config.yml`](../../infra/observability/promtail/promtail-config.yml))
  discovers containers labelled `radio_atlas.observability=true`, parses the
  standardized JSON lines, promotes low-cardinality fields (`service`, `env`,
  `level`, `operation`, `event`, `alert`) to Loki stream labels, and attaches
  high-cardinality identifiers (`request_id`, `run_id`, `trace_id`, `span_id`,
  `job`, `logger`, `status_code`, `route`) as **Loki structured metadata**.
- **Loki** ([`infra/observability/loki/loki-config.yml`](../../infra/observability/loki/loki-config.yml))
  stores indexed chunks in the `loki_data` volume and exposes the query API at
  `http://localhost:3100`.
- **Docker log rotation** in [`docker-compose.yml`](../../docker-compose.yml)
  caps local container JSON files (`max-size: 10m`, `max-file: 3`).

### Production on Render (Render Log Streams)

Render captures `stdout` from both `radio-atlas-api` and `radio-atlas-ingestion`
(`render.yaml` pins `RADIO_ATLAS_SERVICE_NAME` and `RADIO_ATLAS_LOG_LEVEL=INFO`
on both services). To centralize production logs without adding database or
container load:

1. In the Render dashboard, open **Workspace Settings → Log Streams**.
2. Add a Log Stream endpoint targeting your external log aggregator (for
   example, **Grafana Cloud Loki** via syslog/OTLP, **Better Stack**, or a
   self-hosted Promtail/Alloy syslog receiver).
3. Because every service emits the same JSON envelope to `stdout`, downstream
   pipelines parse `service`, `env`, `level`, `request_id`, `run_id`, and
   `trace_id` with zero application code changes.

---

## 3. Log Retention Policies

Configured in [`infra/observability/loki/loki-config.yml`](../../infra/observability/loki/loki-config.yml)
with Loki's compactor enabled (`retention_enabled: true`, `retention_delete_delay: 2h`):

| Stream / Scope | Retention | Rationale |
| --- | --- | --- |
| Default (`limits_config.retention_period`) | **30 days (`720h`)** | Covers monthly operational reviews and incident investigations |
| Development (`{env="development"}`) | **7 days (`168h`)** | Keeps local/dev disk usage minimal |
| Debug logs (`{level="DEBUG"}`) | **7 days (`168h`)** | Bounds high-volume debug and health-probe output |
| Errors (`{level=~"ERROR\|CRITICAL"}`) | **90 days (`2160h`)** | Preserves failure forensics across quarterly releases |
| Alert events (`{alert=~".+"}`) | **90 days (`2160h`)** | Preserves AI budget/spike and operational alert audit history |
| Local Docker host `json-file` buffer | **30 MB/container** (`3 × 10m`) | Prevents local host disk exhaustion before/outside Promtail |

Configure matching retention buckets in your production Log Stream destination
(e.g., Grafana Cloud Loki retention policy) to maintain parity across
environments.

---

## 4. Log-Based Search & Filtering

A machine-readable catalog of standard queries lives in
[`infra/observability/logging/saved-queries.json`](../../infra/observability/logging/saved-queries.json).

| Investigation | Loki (LogQL) | Render Log Search |
| --- | --- | --- |
| API 5xx failures | `{service="radio-atlas-api", event="http_request", level="ERROR"} \| json \| status_code >= 500` | `"event": "http_request" "level": "ERROR"` |
| Slow API requests (> 1 s) | `{service="radio-atlas-api", event="http_request"} \| json \| duration_ms > 1000` | `"event": "http_request" "duration_ms"` |
| Single HTTP request trace | `{service="radio-atlas-api"} \| request_id=\`<REQUEST_ID>\`` | `"request_id": "<REQUEST_ID>"` |
| Cross-service OTel trace | `{service=~"radio-atlas-.*"} \| trace_id=\`<TRACE_ID>\`` | `"trace_id": "<TRACE_ID>"` |
| Failed worker jobs | `{service="radio-atlas-ingestion", event="job_failed"}` | `"event": "job_failed"` |
| Repeated job failures (≥ 3) | `{service="radio-atlas-ingestion", event="job_failed"} \| json \| consecutive_failures >= 3` | `"consecutive_failures": 3` |
| Single worker job run | `{service="radio-atlas-ingestion"} \| run_id=\`<RUN_ID>\`` | `"run_id": "<RUN_ID>"` |
| Spot storage guard pause | `{service="radio-atlas-ingestion"} \|= "Database at storage limit; spot storage paused"` | `Database at storage limit; spot storage paused` |
| AI usage spikes / budget | `{service="radio-atlas-api", operation=~"ai_usage_alert\|ai_request", level=~"WARNING\|ERROR"}` | `"operation": "ai_usage_alert"` |
| Replay health transitions | `{service="radio-atlas-api", operation="replay_monitoring"}` | `"operation": "replay_monitoring"` |

### Querying Loki directly from the CLI

```sh
curl -G "http://localhost:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={service="radio-atlas-api", event="http_request"}' \
  --data-urlencode 'limit=20'
```
