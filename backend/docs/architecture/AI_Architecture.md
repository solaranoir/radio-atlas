# AI Architecture

Phase 4 Story 9.1. How Radio Atlas's AI subsystem fits together: QSO Stories
written by a model from evidence our own code gathered, statistical
forecasts that need no model at all, and the guard, evaluation and
monitoring around them. Each part has its own document; this page is the
map.

| Part | Code | Document |
| --- | --- | --- |
| Evidence engine | `app/ai/evidence/` | [Evidence Data Model](Evidence_Data_Model.md) |
| Prompt templates | `app/ai/prompts/` | [Prompt Templates](Prompt_Templates.md), [Prompt Catalog](Prompt_Catalog.md) |
| Providers and the guard | `app/ai/providers/`, `app/ai/guard/` | [AI Provider Contract](AI_Provider_Contract.md) |
| QSO Stories | `app/ai/stories/` | [QSO Story Contract](QSO_Story_Contract.md), [QSO Story API](../api/QSO_Story_API.md) |
| Forecasts | `app/forecast/` | [Forecast Engine](Forecast_Engine.md), [Forecast API](../api/Forecast_API.md) |
| Evaluation and review | `app/ai/evaluation/` | [Evaluation Rubric](Evaluation_Rubric.md), [Evaluation Harness](Evaluation_Harness.md), [Human Review Workflow](Review_Workflow.md) |
| Load and degradation | `benchmarks/ai_load.py` | [AI Load Test](../testing/AI_Load_Test.md) |

## Principles

These come from the ADRs and hold everywhere below:

- **Facts come from code, words from the model (ADR-004).** The model never
  looks anything up. Our code retrieves and ranks evidence, the model may
  only explain it, every sentence cites it, and code checks every number,
  time and date against what was cited.
- **Spend is capped in code (ADR-011).** Every model call goes through one
  guard that charges a $2 daily budget before the call is sent, on Claude
  Haiku 5.5. Stories are generated once per event and stored permanently;
  nothing regenerates on a schedule.
- **Forecasts are statistics, not AI.** They are computed from our own
  rollups by models we can backtest, and cost nothing to serve.
- **Off by default.** QSO Stories need `RADIO_ATLAS_QSO_STORIES_ENABLED`,
  an API key and a visitor salt. Development and CI use the mock provider
  and never make paid calls.
- **Something is always shown.** When no story can be had, visitors get the
  previous story or the evidence on its own, never an error page.

## The evidence-to-story pipeline

```mermaid
flowchart TD
    V[Visitor: POST /qso-stories] --> API[QSO Story API<br>validation, visitor hash]
    API --> SVC[QSOStoryService.story_for]
    SVC -->|stored, settled, same prompt and model| CACHED[cached story]
    SVC --> RET[EvidenceRetriever<br>anomalies, rollups, statistics,<br>stations, solar]
    RET --> RANK[build_bundle<br>score, de-duplicate, rank, at most 40]
    RANK -->|no items| EVONLY[unavailable:<br>evidence on its own]
    RANK --> PROMPT[PromptLibrary.render<br>qso_story@1, numbered evidence]
    PROMPT --> GUARD[GuardedModel.complete<br>rate limits, budget, retries,<br>timeouts, output and safety checks]
    GUARD --> PROV[LLMProvider<br>Anthropic or mock]
    PROV --> GUARD
    GUARD -->|answer| CONTRACT[story_check<br>schema, sections, citations, confidence]
    CONTRACT --> GROUND[ground<br>every fact in the evidence it cites]
    GROUND -->|ungrounded| REVISE[one revision<br>in the same conversation]
    REVISE --> GUARD
    GROUND -->|grounded| STORE[(qso_stories,<br>evidence_bundles)]
    STORE --> GEN[generated story]
    GUARD -->|unavailable| FALLBACK[previous story,<br>or evidence on its own]
    GROUND -->|still ungrounded| FALLBACK
```

1. **Request.** The API validates the event (an anomaly id, a window or a
   path) and hashes the visitor's address with a secret salt for rate
   limits. Concurrent requests for the same event share one generation,
   and share its fallback if it fails.
2. **Cache.** A settled story for the event, prompt version and model is
   served without touching the model. Stories are kept permanently.
3. **Evidence.** Retrieval reads our own tables, cheapest first; ranking
   keeps the most relevant and reliable 40 items, deterministically, so the
   same data always gives the same bundle and fingerprint.
4. **Prompt.** The selected template version renders the subject and the
   numbered evidence. Templates are versioned files whose hashes are
   locked; a changed prompt is a new version.
5. **Guard.** Rate limits, the daily budget, retries with backoff, timeouts,
   and output checks (complete, well-formed, no links, markup or email
   addresses). Every call is logged and counted.
6. **Contract and grounding.** The story's structure is checked, then every
   number, time and date is matched to the evidence each section cites.
   One revision is allowed; a story still ungrounded is never shown.
7. **Storage.** The story, its evidence bundle and its provenance (template,
   hash, model, tokens, cost) are stored, and each sentence is tagged with
   the evidence that supports it.
8. **Review.** Visitors can flag a story; low-scoring or flagged stories go
   to the human review queue, and a reviewer can withdraw one.

## The forecast pipeline

```mermaid
flowchart TD
    C[Client: GET /forecasts/bands or /stations] --> API[Forecast API<br>validation, band and mode scoping]
    API --> CACHE[ForecastCache<br>once per rollup hour, shared]
    CACHE -->|fresh| RESP[forecasts and unavailable targets]
    CACHE --> FS[ForecastService]
    FS --> LOAD[load_inputs<br>29 days of hourly rollups,<br>solar readings, collected hours]
    LOAD --> DB[(analytics_band_hourly,<br>analytics_station_hourly,<br>solar_conditions)]
    FS --> THR[opening threshold<br>25% of the typical daily peak]
    FS --> MODEL[SeasonalBaselineModel<br>or PersistenceModel]
    MODEL --> CONF[confidence<br>history, freshness, solar match]
    CONF --> CHECK[check_forecast<br>contract, no future data]
    CHECK --> CACHE
    CHECK -->|broken| FAILED[unavailable: forecast_failed]
    FS -->|no history| NOHIST[unavailable: no_history]
```

- **Inputs** are only rollups complete at the time of the forecast, so a
  forecast never sees the future and can be replayed exactly in backtests.
- **"Open"** means at least 25% of the band's typical daily peak
  (`opening-v2`): every ingested band is heard somewhere every hour, so the
  question is how strongly it is open.
- **Models** are pure functions of their inputs. The seasonal baseline
  weights the same hour on recent days; persistence repeats yesterday and
  exists to be beaten.
- **Confidence** is the product of drivers, each with a reason in words.
- **Backtests** (`python -m app.forecast.backtest`) replay forecasts on
  exported rollups and score calibration; the rubric's forecast criteria
  are measured from them.

## Providers and failover

```mermaid
flowchart LR
    G[GuardedModel] --> P{RADIO_ATLAS_AI_PROVIDER}
    P -->|mock, default| M[MockLLMProvider<br>scripted, free]
    P -->|anthropic| A[AnthropicProvider<br>Claude Haiku 5.5]
    A -->|retryable error| G
    G -->|retry with backoff,<br>within the deadline| A
    G -->|gave up| F[fallback:<br>previous story or evidence]
```

- **One interface.** Every provider implements `LLMProvider.stream`; the
  guard collects the stream. Recorded and scripted providers make tests
  free and repeatable.
- **One provider at a time.** There is no second model provider to fail
  over to. That is deliberate: a second provider would need its own
  prompt tuning, evaluation and budget, and stories already degrade to the
  previous story or the evidence.
- **Retries are the guard's job.** The Anthropic SDK makes exactly one
  attempt. The guard retries only retryable errors (timeouts, overload, 5xx,
  429) up to 3 attempts with exponential backoff and jitter, honouring
  `retry-after`, within a 120-second deadline, and charges each attempt to
  the budget. Credentials or bad requests are not retried.
- **Degradation.** When the provider is slow or down, a request ends at the
  deadline with `provider_unavailable`, and visitors see the previous story
  or the evidence. Waiting requests for the same event share that result
  instead of queueing for another attempt each (see the
  [AI Load Test](../testing/AI_Load_Test.md)).

## Observability

- **Logs:** one `ai_request` record per call (template, tokens, cost,
  latency, check results) and one `ai_call` per attempt; never prompts,
  answers or visitors.
- **Usage:** `ai_usage_days` per feature and endpoint, and spend in
  `ai_spend_days`, both shown by `GET /health/ai`.
- **Alerts:** log records for 80% of the budget, budget refusals and usage
  spikes.

## Data

| Table | Holds |
| --- | --- |
| `evidence_bundles` | Bundles, by fingerprint |
| `qso_stories` | Stories, permanently, with provenance and `withdrawn_at` |
| `ai_spend_days` | Spend per UTC day, for the budget |
| `ai_usage_days` | Requests, tokens and cost per day, feature and endpoint |
| `review_items`, `review_annotations`, `review_flags` | The review queue |

Forecasts are not stored: they are cheap to recompute and cached in memory
until the next rollup.
