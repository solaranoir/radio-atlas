# Metrics Collection

Phase 5 Story 2.2 (#196; see [ADR-012](../adr/adr-012.md)). Radio Atlas exports
Prometheus metrics covering API latency and error rates, ingestion and scheduled
job throughput, AI token usage and USD spend, and frontend Real User Monitoring
(Web Vitals, globe FPS, and client API latency).

---

## 1. Scrape Endpoints & Security

| Service | Endpoint | Configuration |
| --- | --- | --- |
| `radio-atlas-api` | `GET /metrics` | Enabled by default (`RADIO_ATLAS_METRICS_ENABLED=true`). Set `RADIO_ATLAS_METRICS_TOKEN` in production to require `Authorization: Bearer <token>`. |
| `radio-atlas-ingestion` | `http://worker:<port>/metrics` | Optional local/internal Prometheus HTTP server via `RADIO_ATLAS_WORKER_METRICS_PORT` (`0` = disabled on Render; set `9101` in Docker Compose). |
| `radio-atlas-frontend` | `POST /api/v1/observability/rum` | Opt-in browser collector (`VITE_OBSERVABILITY_RUM_ENABLED=true`). Accepts bounded batches (max 25 samples) with strict label allowlists; returns `202 Accepted`. |

Metrics are held in-process in `METRICS_REGISTRY`
([`backend/app/observability/metrics.py`](../../backend/app/observability/metrics.py))
with zero writes to `radio-atlas-db`.

---

## 2. Metric Catalog

### API Health
- `radio_atlas_http_requests_total{method, route, status_class}` — Counter
- `radio_atlas_http_errors_total{method, route, status_code}` — Counter (4xx / 5xx)
- `radio_atlas_http_request_duration_seconds{method, route}` — Histogram (buckets `5 ms` – `30 s`)
- `radio_atlas_http_requests_in_flight{method}` — Gauge

### Ingestion & Scheduled Jobs
- `radio_atlas_ingestion_records_total{provider, outcome}` — Counter (`persisted`, `dropped_storage_guard`, `failed`)
- `radio_atlas_ingestion_batch_duration_seconds{provider}` — Histogram
- `radio_atlas_storage_guard_paused` — Gauge (`1` paused, `0` active)
- `radio_atlas_job_runs_total{job, operation, outcome}` — Counter (`completed`, `completed_with_warnings`, `failed`)
- `radio_atlas_job_duration_seconds{job, operation}` — Histogram
- `radio_atlas_job_consecutive_failures{job}` — Gauge

### AI Usage & Cost
- `radio_atlas_ai_requests_total{purpose, provider, model, outcome}` — Counter
- `radio_atlas_ai_tokens_total{purpose, provider, model, direction}` — Counter (`input`, `output`)
- `radio_atlas_ai_cost_usd_total{purpose, provider, model}` — Counter (USD)
- `radio_atlas_ai_latency_seconds{purpose, provider, model}` — Histogram
- `radio_atlas_ai_budget_ratio{provider}` — Gauge (fraction of UTC daily budget spent)

### Frontend Performance (RUM)
- `radio_atlas_frontend_web_vital_ms{metric, view}` — Histogram (`LCP`, `INP`, `FCP`, `TTFB`)
- `radio_atlas_frontend_cls_score{view}` — Histogram
- `radio_atlas_frontend_globe_fps{view}` — Histogram
- `radio_atlas_frontend_api_duration_ms{endpoint_group, outcome}` — Histogram
- `radio_atlas_frontend_rum_events_total{kind, view}` — Counter

---

## 3. Running Locally with Prometheus

```sh
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d
```

Prometheus UI is available at `http://localhost:9090` scraping
[`infra/observability/prometheus/prometheus.yml`](../../infra/observability/prometheus/prometheus.yml).
