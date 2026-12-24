# Production Alerting & Runbooks

Phase 5 Story 2.5 (#199; see [ADR-012](../adr/adr-012.md)). Prometheus evaluates
[`infra/observability/prometheus/alerts.yml`](../../infra/observability/prometheus/alerts.yml)
and routes notifications through Alertmanager
([`infra/observability/alertmanager/alertmanager.yml`](../../infra/observability/alertmanager/alertmanager.yml))
with severity-based routing and inhibition rules. Thresholds are mirrored in
[`backend/app/observability/alerts.py`](../../backend/app/observability/alerts.py).

---

## 1. Alerting Thresholds

| Alert | Severity | Condition | Hold (`for`) | Service |
| --- | --- | --- | --- | --- |
| `RadioAtlasAPIDown` | `critical` | `up{job="radio-atlas-api"} == 0` | `2m` | `radio-atlas-api` |
| `RadioAtlasAPIErrorRateWarning` | `warning` | 5xx rate ≥ 1% (≥ 20 reqs / 5m) | `5m` | `radio-atlas-api` |
| `RadioAtlasAPIErrorRateCritical` | `critical` | 5xx rate ≥ 5% (≥ 20 reqs / 5m) | `5m` | `radio-atlas-api` |
| `RadioAtlasAPIHighLatencyP95` | `warning` | HTTP p95 ≥ 2.0 s (≥ 20 reqs / 5m) | `5m` | `radio-atlas-api` |
| `RadioAtlasSpotStorageGuardPaused` | `critical` | `radio_atlas_storage_guard_paused == 1` | `2m` | `radio-atlas-ingestion` |
| `RadioAtlasIngestionFailureSpike` | `critical` | Failed ingestion records > 0 over 5m | `5m` | `radio-atlas-ingestion` |
| `RadioAtlasJobConsecutiveFailuresWarning` | `warning` | `consecutive_failures >= 2` | `1m` | `radio-atlas-ingestion` |
| `RadioAtlasJobConsecutiveFailuresCritical` | `critical` | `consecutive_failures >= 3` | `1m` | `radio-atlas-ingestion` |
| `RadioAtlasAggregationJobSlow` | `warning` | `aggregation.daily` p95 ≥ 90 min (`5400s`) | `5m` | `radio-atlas-ingestion` |
| `RadioAtlasAIProviderDegradation` | `critical` | `provider_unavailable` ≥ 20% (≥ 3 reqs / 10m) | `2m` | `radio-atlas-api` |
| `RadioAtlasAIDailyBudgetWarning` | `warning` | `radio_atlas_ai_budget_ratio >= 0.80` | `5m` | `radio-atlas-api` |
| `RadioAtlasAIDailyBudgetExhausted` | `critical` | `budget_exhausted` count > 0 over 15m | `1m` | `radio-atlas-api` |
| `RadioAtlasAIOutputRejectionSpike` | `warning` | `output_rejected` ≥ 30% (≥ 5 reqs / 15m) | `5m` | `radio-atlas-api` |
| `RadioAtlasFrontendLCPDegraded` | `warning` | LCP p75 ≥ 4,000 ms (≥ 10 samples / 15m) | `15m` | `radio-atlas-frontend` |
| `RadioAtlasFrontendLowGlobeFPS` | `warning` | Globe p50 FPS < 24 (≥ 10 samples / 15m) | `15m` | `radio-atlas-frontend` |

---

## 2. Routing & Inhibition

- **Critical alerts**: grouped within `15s`, repeated every `1h` via `critical-webhook`.
- **Warning alerts**: grouped within `30s`, repeated every `6h` via `warning-webhook`.
- **Inhibition rules** prevent alert storms:
  - `RadioAtlasAPIDown` suppresses `RadioAtlasAPIErrorRate*` and `RadioAtlasAPIHighLatencyP95`.
  - `RadioAtlasAPIErrorRateCritical` suppresses `RadioAtlasAPIErrorRateWarning`.
  - `RadioAtlasJobConsecutiveFailuresCritical` suppresses `RadioAtlasJobConsecutiveFailuresWarning`.
  - `RadioAtlasAIDailyBudgetExhausted` suppresses `RadioAtlasAIDailyBudgetWarning`.

---

## 3. Operator Runbooks

### `RadioAtlasAPIDown`
Check Render service status, recent deploy logs (`{service="radio-atlas-api", level="ERROR"}`), and `GET /health`. Verify `alembic upgrade head` succeeded in the pre-deploy step.

### `RadioAtlasAPIErrorRate` / `RadioAtlasAPIHighLatencyP95`
Open the **API Health** dashboard, inspect failing route templates, and jump from error log lines (`"event": "http_request" "level": "ERROR"`) to Tempo traces via `trace_id`. Check for PostgreSQL `503 query_timeout` cancellations or DB restarts (`docs/deployment/Render.md`).

### `RadioAtlasIngestionFailureSpike` / `RadioAtlasJobConsecutiveFailures`
Open **Ingestion & Job Health**, inspect `/api/v1/sentinel/incidents`, and query Loki for `{service="radio-atlas-ingestion", event="job_failed"}`. Follow [`docs/deployment/Render.md#if-the-disk-fills`](../deployment/Render.md#if-the-disk-fills) immediately if `RadioAtlasSpotStorageGuardPaused` is firing.

### `RadioAtlasAIProviderDegradation` / `RadioAtlasAIDailyBudget`
Inspect `GET /health/ai` and the **AI Usage & Cost** dashboard. Cached stories continue serving when the budget cap or provider outage triggers; verify Anthropic status or adjust `RADIO_ATLAS_AI_DAILY_BUDGET_USD` only after reviewing spend logs (`ADR-011`).

### `RadioAtlasFrontendPerformance`
Inspect **Frontend Performance** dashboard by view (`globe`, `statistics`, `forecasts`) and correlate slow client API timings with backend route latency.
