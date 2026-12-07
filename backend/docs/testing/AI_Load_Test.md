# AI Load Test

Phase 4 Story 10.3. How QSO Stories and forecasts behave when many
visitors arrive at once, and when the model provider is slow or failing.
The harness is [`benchmarks/ai_load.py`](../../benchmarks/ai_load.py). Raw
results are in [`benchmarks/results/ai.json`](../../benchmarks/results/ai.json)
(recorded 2026-12-07, full scale).

**No paid calls.** The test uses the mock provider with injected latency and
failures (ADR-011). It measures what our code adds under concurrency:
de-duplication, caching, rate limits, retries, timeouts and fallbacks. How
fast and how reliable Claude Haiku 5.5 really is gets measured in the paid
evaluation (#239).

## Summary

- **One popular event costs one model call.** 100 visitors asking for the
  same story at once made 1 call; 99 waited for it and were served the
  result. Afterwards the story is cached and served in well under 1 ms.
- **Distinct events run in parallel.** 20 different events made 20 calls
  concurrently, finishing in about one model latency (p95 4.7 s for a 4 s
  model).
- **A 30% provider failure rate is absorbed by retries.** All 20 stories
  were generated, using 28 calls; the retries raised p95 from about 4.7 s
  to 9.5 s.
- **A provider slower than the timeout ends in the fallback at the
  deadline.** Requests stop at the 120 s deadline (two 60 s attempts) and
  return `unavailable` with `provider_unavailable`, never hanging.
- **Fixed in this story: one failing event no longer queues its visitors.**
  Before, when generation for an event failed, each waiting request retried
  in turn, so the 50th visitor waited about 50 × 120 s. Now visitors waiting
  on the same event share the first attempt's fallback: 50 visitors made 2
  calls and all got their answer at 120 s.
- **Forecasts are computed once per rollup hour.** 50 concurrent visitors
  on a cold cache caused 5 history loads (one per band), p50 1.8 s. Every
  later request was served from the cache: p50 33–35 ms, p95 under 45 ms,
  no further loads.

## Results

Latencies in milliseconds. The mock model takes 4 s per call.

### QSO Stories

| Scenario | Requests | p50 | p95 | Max | Outcome | Model calls |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| 20 distinct events at once | 20 | 3,924 | 4,659 | 4,731 | 20 generated | 20 (20 concurrent) |
| 100 visitors, one event | 100 | 3,428 | 3,429 | 3,429 | 1 generated, 99 shared | 1 |
| ... the same 100 again | 100 | 0.0 | 0.0 | 0.2 | cached | 0 |
| Provider fails 30% of calls | 20 | 4,478 | 9,456 | 10,064 | 20 generated | 28 |
| Provider takes 90 s (timeout 60 s), 10 events | 10 | 120,084 | 120,085 | 120,085 | 10 unavailable | 20 |
| Provider takes 90 s, 50 visitors on one event | 50 | 120,014 | 120,014 | 120,015 | 50 unavailable | 2 |

### Forecasts

`GET /api/v1/forecasts/bands` (5 bands), 50 concurrent clients per round,
through the real API over an in-memory history that takes 0.3 s per load.

| Round | p50 | p95 | Max | Status | History loads (total) |
| --- | ---: | ---: | ---: | --- | ---: |
| Cold cache | 1,787 | 1,788 | 1,818 | 50 × 200 | 5 |
| Warm 1 | 35 | 42 | 43 | 50 × 200 | 5 |
| Warm 2 | 33 | 36 | 37 | 50 × 200 | 5 |

The cold round takes about 5 × 0.3 s because the five bands' histories load
one after another. Loading them concurrently would bring a cold request
near 0.3 s, but it happens once an hour and would put five queries on the
small database at once, so it's left as it is.

## The degradation fix

`QSOStoryService.story_for` holds a per-event slot so that concurrent
requests for one event make one model call. The first request generates;
the rest wait on the slot's lock and then read the cache.

When generation failed, nothing was cached, so each waiting request found
an empty cache and tried again, one after another. With a provider slower
than the timeout, the nth visitor waited n × 120 s.

Now the slot remembers the failed attempt's fallback (the previous story or
the evidence alone). Requests that were already waiting return it at once.
The slot is dropped when the last of them leaves, so the next request after
that tries the provider again. A unit test covers it
(`test_requests_waiting_on_a_failed_generation_share_its_fallback`).

## Running it

From the repository root, in the API container (no database or network
needed):

```sh
docker-compose run --rm --no-deps -v "$PWD/backend:/code" api \
  python -m benchmarks.ai_load
```

The full run takes about 5 minutes, most of it the 120 s deadline
scenarios. For a quick check, scale every latency and timeout down together:

```sh
LOADTEST_AI_SCALE=0.05 python -m benchmarks.ai_load   # writes results/ai-scale-0.05.json
```

A scaled run keeps the same shape: divide its times by the scale to compare
with the baseline.

## Caveats

- **In-process.** One event loop, no HTTP server for stories and no
  network. Real requests add the API and network time measured in
  [Load Test Baselines](Load_Test_Baselines.md).
- **Mock latency.** 4 s per story is an assumption based on the
  prompt's size (about 3,000 input and up to 2,000 output tokens); real
  latency varies.
- **Assumed database time.** 0.3 s per forecast history load is an
  estimate for the 29-day query on the production database plan, not a
  measurement.
- **One process.** De-duplication and the forecast cache are per process.
  With several API workers, each worker generates or computes once.
- **Rate limits and budget.** The guard's limits are not reached at these
  volumes. Behaviour at the limits is covered by unit tests in
  `tests/unit/ai/guard/`.
