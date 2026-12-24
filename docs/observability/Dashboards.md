# Monitoring Dashboards

Phase 5 Story 2.4 (#198; see [ADR-012](../adr/adr-012.md)). Four version-controlled
Grafana dashboards are auto-provisioned under the **Radio Atlas** folder alongside
pre-linked Prometheus, Loki, and Tempo datasources.

---

## 1. Provisioned Dashboards

| Dashboard | UID | File | What It Surfaces |
| --- | --- | --- | --- |
| **Radio Atlas — API Health** | `radio-atlas-api-health` | [`api-health.json`](../../infra/observability/grafana/dashboards/api-health.json) | Request rate, 5xx error rate, p50/p95/p99 latency, in-flight requests, per-route errors, correlated API warning/error logs |
| **Radio Atlas — Ingestion & Job Health** | `radio-atlas-ingestion-jobs` | [`ingestion-and-jobs.json`](../../infra/observability/grafana/dashboards/ingestion-and-jobs.json) | `SpotStorageGuard` state, NOAA & PSK Reporter throughput, batch flush p95, scheduled job runs/duration/consecutive failures, worker error logs |
| **Radio Atlas — AI Usage & Cost** | `radio-atlas-ai-usage-cost` | [`ai-usage-and-cost.json`](../../infra/observability/grafana/dashboards/ai-usage-and-cost.json) | Daily UTC budget gauge, 24h USD spend, token rate by direction/model, request outcomes (`completed`, `budget_exhausted`, `provider_unavailable`, `output_rejected`), latency p95, AI alert logs |
| **Radio Atlas — Frontend Performance** | `radio-atlas-frontend-perf` | [`frontend-performance.json`](../../infra/observability/grafana/dashboards/frontend-performance.json) | Core Web Vitals p75 (`LCP`, `INP`, `FCP`, `TTFB`, `CLS`), globe rendering p50 FPS, client-observed API latency by endpoint group, RUM beacon rate |

---

## 2. Cross-Signal Correlation (Metrics ↔ Logs ↔ Traces)

Configured in [`datasources.yml`](../../infra/observability/grafana/provisioning/datasources/datasources.yml):

- **Loki → Tempo**: Any JSON log line containing `"trace_id"` exposes a clickable **TraceID** derived field linking directly to the trace waterfall in Tempo.
- **Tempo → Loki**: Viewing any span in Tempo provides a one-click jump to `{service=~"radio-atlas-.*"} | trace_id=...` logs in Loki.
- **Tempo → Prometheus**: Spans link back to Prometheus metrics over the surrounding 5-minute window.

---

## 3. Running Locally or Importing to Grafana Cloud

```sh
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d
```

Open Grafana at `http://localhost:3000` (default dev credentials: `admin` / `radio-atlas-dev`; override via `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD`). The four JSON files can also be imported directly into Grafana Cloud with identical Prometheus, Loki, and Tempo datasource UIDs.
