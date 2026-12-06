# QSO Story Contract

Phase 4 Story 4.1 defines what a QSO Story is: its structure, its citations,
and what is stored with it. This document is the contract for
`app/ai/stories/models.py`. The prompt that asks for a story is
[`qso_story`](Prompt_Catalog.md#qso_story); Story 4.2 generates and caches
stories, Story 4.3 adds grounding checks and fallbacks, and Story 4.4 serves
them.

## Decision record

A QSO Story explains one radio event (an anomaly, a time window or a path)
in a headline and three fixed sections, each citing the evidence it relies
on. The model returns citations as the evidence numbers it was shown; the
stored story resolves them to evidence ids and keeps the whole evidence
bundle, so any sentence can be traced to evidence and any evidence to
observations (ADR-004). Every story records the exact prompt version, the
evidence fingerprint and the model, which together are its cache key.

Existing artifacts informing this decision:

- [ADR-004](../../../docs/adr/adr-004.md): AI output exposes its evidence;
  an AI panel separates "Observed Evidence" from "AI Interpretation", and
  shows a high, medium or low confidence indicator.
- [Evidence Data Model](Evidence_Data_Model.md): bundles are built per
  request and stored with the story; `fingerprint()` is the story cache key.
- [Prompt Catalog](Prompt_Catalog.md): `qso_story@1` already asks for this
  structure, so this story needs no new prompt version.
- The Story 2.3 guard: a story that breaks the contract is rejected before
  it is stored or shown, and is paid for but not retried.

Alternatives considered:

- **Free-form narrative with inline `[n]` markers.** Reads naturally, but
  which sentence a marker supports is ambiguous, and checking it means
  parsing prose. Fixed sections with citation lists are checkable.
- **Citations per sentence.** The finest grain, but it multiplies output
  tokens and failure points for a three-section story. Per-section
  citations plus the grounding checks in Story 4.3 are enough.
- **Storing only evidence ids.** Smaller, but rollups are rebuilt and raw
  spots expire, so the facts behind an id could change. The bundle is a few
  kilobytes and fixes what the story was based on.

## Structure

| Part | Meaning |
| --- | --- |
| `headline` | A one-line summary |
| `sections` | Exactly three, in this order: `observation` (what was measured), `explanation` (the likely cause), `context` (how unusual it was and what it means for someone listening) |
| `confidence` | `high`, `medium` or `low`, shown as ADR-004's confidence indicator |
| `enough_evidence` | `false` when the evidence can't support an explanation |
| `limitations` | What the evidence can't show, or empty |

Each section has its `text` and its `citations`.

## Citations

| Section | Must cite |
| --- | --- |
| `observation` | At least one item: it reports measurements. Exempt when the bundle is empty; it then says nothing was found |
| `explanation` | At least one item, unless `enough_evidence` is false or the bundle is empty; it then says what is missing |
| `context` | Optional: it may only explain general concepts, which need no citation |

- The model cites by the numbers shown in the prompt, `1` to `n`. A number
  outside that range is a contract problem.
- The stored story holds evidence ids, resolved through
  `RenderedPrompt.evidence_ids`, with duplicates removed and the order of
  first citation kept. `QSOStory.cited()` lists every id the story cites.
- `build_story` refuses to resolve citations unless the prompt's evidence
  and the provenance fingerprint both match the bundle, so a story is
  never matched to evidence it wasn't shown.

## Rules checked in code

`check_story(output, bundle)` lists every problem at once. The schema can't
express these, and the prompt asks for less, so a near miss isn't paid for
twice:

| Rule | Prompt asks | Check rejects |
| --- | --- | --- |
| Headline | At most 12 words | Empty, or over 16 words or 120 characters |
| Sections | Three, in order | Any other number or order |
| Section length | One to three sentences | Empty, or over 4 sentences or 700 characters |
| Citations | Numbers from the evidence | Numbers outside `1` to `n`; missing where required (above) |
| Confidence | Never above the evidence relied on | Higher than every item the story cites |
| Not enough evidence | Low confidence | Any other confidence; `enough_evidence` true with an empty bundle |
| Limitations | One sentence | Over 300 characters |

Sentences are counted at `.`, `!` or `?` followed by a space and a capital
letter, digit or quote, so decimals (`14.074`) and times (`14:00`) don't
count as sentence ends.

`story_check(bundle)` wraps these as an output check for
`GuardedModel.complete(..., checks=[...])`, together with the schema
parse. A failure becomes `AIUnavailableError("output_rejected")`, so a
broken story is never stored or shown. Whether each claim is actually
supported by what it cites is Story 4.3.

## Stored story

`QSOStory`:

| Field | Meaning |
| --- | --- |
| `schema_version` | `"1"` |
| `id` | A UUID; each generation is a new story, including regenerations |
| `subject` | What the story explains (the bundle's subject) |
| `headline`, `sections`, `confidence`, `enough_evidence`, `limitations` | As above, trimmed; section citations are evidence ids |
| `evidence` | The whole `EvidenceBundle` the story was written from |
| `provenance` | How it was made (below) |

`StoryProvenance`:

| Field | Meaning |
| --- | --- |
| `template` | The prompt version, for example `qso_story@1` |
| `template_hash` | That version's content hash |
| `bundle_fingerprint` | `EvidenceBundle.fingerprint()`; must match the stored bundle |
| `provider`, `model`, `request_id` | Who answered; `request_id` for support requests to Anthropic |
| `input_tokens`, `output_tokens` | Usage, for cost reporting (Epic 10) |
| `generated_at` | When, timezone-aware |

`provenance.cache_key` is a SHA-256 of the story schema version, the
template hash, the bundle fingerprint and the model. Two requests with the
same key would get a story from the same prompt and the same facts, so
Story 4.2 serves the cached story instead of paying again. A change to the
prompt version, the evidence or the model makes a new key.

## Generating and caching

Story 4.2 (`app/ai/stories/service.py`). `QSOStoryService.story_for(subject,
visitor=..., regenerate=False)` returns the story and whether it was served
from storage:

1. **Look up.** The newest settled story for the event (`subject_key`, a
   hash of the subject), the selected template version and the model. A hit
   is served without touching the evidence tables or the model.
2. **Build the evidence** (`build_evidence`: Epic 1's retriever and ranking)
   and describe the event in one line (`describe_subject`, for example
   `20m FT8 activity anomaly, 2026-11-20 14:00 to 15:00 UTC`). Callsigns in
   the line are reduced to letters, digits and `/`, at most 16 characters,
   because they come from public reports.
3. **Render** the selected `qso_story` template.
4. **Call the guarded model** with `story_check(bundle)`. The guard enforces
   the budget, rate limits, retries and safety checks, so a story that
   breaks the contract is never stored.
5. **Build and store** the `QSOStory`.

The cache key is the event, not the evidence fingerprint, as the cost
decision for this story says: checking the fingerprint would mean running
the evidence queries on every request against the 0.1-CPU database.
`provenance.cache_key` still records exactly which prompt, evidence and model
made each story.

**Settled stories.** Rollups for a recent window are still being written,
so a story about it may rest on incomplete facts. A story is *settled* when
its evidence was built after `settles_at(subject)`:

- windows up to 48 hours (hourly rollups): 75 minutes after the hour the
  window ends in, past the hourly rollup at :15;
- longer windows (daily rollups): 02:30 UTC the day after the day the window
  ends in, past the second daily rebuild at 02:00.

Every story is stored, but only settled stories are reused. A request for a
recent event generates a new story until its window settles.

**Regeneration** always calls the model, is limited per event by the guard
(default 3 a day), and the new story is served from then on.

**Concurrent requests** for the same story wait for one generation instead of
each paying for their own (one lock per event, template and model; the API
runs as one instance).

Only `SubjectNotFoundError` (an unknown anomaly) reaches the caller; every
other failure falls back (below).

**Storage** (Render's database is capped at 30 GB). Stories live in
`qso_stories`, with the story as JSON without its evidence, about 1.3 KB.
Evidence bundles live once per fingerprint in `evidence_bundles`, so
regenerations of one event share one. A full 40-item bundle is about 37 KB
of JSON, which Postgres compresses on disk to an estimated 4–10 KB. The daily
budget caps generations at about 1,300 a day, so storage grows by at most
about 15 MB a day (about 5 GB a year) even if every call were a new story;
real use is far below that. Nothing is deleted: stories are kept so they
needn't be paid for again.

`get_story_service()` builds the one service per process from settings,
with the stored budget and story tables.

## Grounding

Story 4.3 (`app/ai/stories/grounding.py`). Every narrative claim must be
traceable to evidence. The claims that can be checked without another model
call are facts: numbers, times and dates. `ground(output, bundle)` checks
that each section states only facts from its evidence:

| Section | Facts may come from |
| --- | --- |
| `observation`, `explanation` | The items the section cites, and the event's own window |
| `context` | Any item in the bundle, the event's window, and whole numbers 0 to 10 (general scales such as the Kp index's 0 to 9) |

- An item's facts are the numbers, times and dates in its statement, its
  metric values and expected values, and its window.
- Numbers are compared as values (`7.0` is `7`, `41,230` is `41230`), and
  signs are ignored ("fell by 11.4 dB" for `-11.4`).
- Rounding is not allowed: the prompt forbids it, and "about 40,000" for
  41,230 is the drift this exists to catch.
- Band names (`20m`, `70cm`) are names, not measurements. Numbers inside
  words (`FT8`, `G3`, callsigns) are skipped.

Whether a named mechanism is really supported ("likely a geomagnetic storm")
can't be checked this way. It is left to the prompt's rules and the
evaluation harness (Epic 7).

**Revision.** A story with ungrounded facts gets one revision. The
conversation is sent back with the model's answer and a message listing
each problem, for example `observation: 40000 not in the evidence it cites`,
asking for a rewrite from the evidence in the same JSON shape. The revision
is charged to the budget like any call, but not to the visitor's rate limit
(it is part of the same request). A story still ungrounded after revision is
not stored.

**Sentence tags.** Grounding also tags every sentence with the evidence
supporting it: the cited items (any bundle item, for `context`) whose facts
appear in the sentence, or the section's citations for a sentence with no
facts. Stored sections carry `sentences`, each with its text and evidence
ids, so a claim can be traced to items and not just to its section. The
API can show these as citation markers.

## Fallbacks

`story_for` always returns a `StoryResult`:

| `status` | Meaning |
| --- | --- |
| `generated` | A new story, made for this request |
| `cached` | A stored story for this event, prompt version and model |
| `previous` | No new story could be had; the newest stored story for the event is served instead, even if unsettled or from an older prompt version |
| `unavailable` | No story at all; `evidence` holds the bundle to show on its own (ADR-004's Observed Evidence panel) |

For `previous` and `unavailable`, `reason` says why and `message` is safe to
show visitors:

| `reason` | When | Model called? |
| --- | --- | --- |
| `insufficient_evidence` | The bundle has no items | No |
| `budget_exhausted` | The day's $2 is spent | No |
| `rate_limited` | The visitor, or this event's regenerations, hit a limit (`retry_after_seconds` set) | No |
| `provider_unavailable` | Timeouts, overload or server errors after retries | Yes |
| `output_rejected`, `refused` | The answer broke the contract, failed safety checks, or was refused | Yes |
| `ungrounded` | Still ungrounded after the revision | Yes, twice |
| `misconfigured` | Credentials, an unknown model, an unpriced model | Maybe |

A failed regeneration therefore serves the story the visitor already had.

## Stories in this epic

| Story | Adds |
| --- | --- |
| 4.2 | The service above: evidence, the subject line, rendering, the guarded call, storage, caching by event and regeneration |
| 4.3 | Grounding, the revision, sentence tags and fallbacks (above) |
| 4.4 | The API, with evidence expansion and regeneration |
| 4.5 | Prompt assembly and end-to-end scenario tests (below) |

## Tests

`tests/unit/ai/stories/test_story_contract.py` checks that `StoryOutput`
matches the shipped `qso_story` schema field for field, schema problems
(missing and extra fields, invalid JSON), citation resolution and
de-duplication, the round trip through JSON, refusal to resolve against
other evidence, every structure rule, confidence against cited evidence,
the insufficient-evidence and empty-bundle cases, sentence counting, use as
a guard check, the cache key, and provenance validation.

`test_service.py` runs the service with a scripted model and in-memory
storage:
- generation and storage, and the prompt it sends;
- serving stored stories without evidence or model calls;
- unsettled stories not being reused;
- cache misses on a new template version or model;
- regeneration and its per-event limit;
- concurrent requests sharing one generation;
- rejected stories not being stored, and no locks left behind.

`test_grounding.py` checks fact extraction (numbers with separators and
signs, times, dates, band names and words skipped), grounded and tagged
stories, facts missing from the cited evidence, facts from uncited items,
the context rules, the event window, metric values and the revision message.
`test_service.py` also covers sentence tags in stored stories, one revision
then success, still ungrounded after revision, no model call for an empty
bundle, and serving the previous story when the budget is spent or a
regeneration is rate limited.

`test_subjects.py` covers the subject line, callsign cleaning, subject keys
and settle times. `tests/integration/ai/test_story_repository.py` checks
storage on Postgres (newest settled story, lookup by template and model,
bundles stored once, stories stored without their bundle, and `latest_any`
for fallbacks), and that an empty window in the real evidence tables gets
evidence only, without a model call.

`test_prompt_assembly.py` (Story 4.5) checks the request the service sends
the model: the selected template's system prompt, `max_tokens` and output
schema; the event line first and the evidence in one fence; citation numbers
in bundle order, matching the stored story's evidence ids; what wasn't found
listed after the evidence; evidence text that can't close the fence or add
numbered items; station names reduced in the event line; and the same
request for the same event and evidence.

`tests/integration/ai/test_story_scenarios.py` (Story 4.5) runs stories end
to end on seeded scenarios with known numbers. Everything is real except the
model, which is scripted to write from the evidence numbers in the prompt it
receives:
- **G4 storm blackout:** a grounded story from the real evidence engine,
  sentence tags pointing at the items that hold each number, context drawing
  on an uncited item, stored on Postgres and then served from storage.
- **Drifted and misattributed numbers:** a rounded count and a real Kp value
  cited to the wrong item are both named in the revision request; the
  revised story is stored.
- **Still ungrounded:** nothing is stored, and the evidence is returned.
- **Evidence that contradicts a storm:** a drop with a quiet Kp. A story
  claiming a storm is revised to say the evidence doesn't explain the drop,
  with low confidence.
- **Thin evidence:** two sparse hours, a flat baseline and no solar data.
  The prompt lists what's missing, a high-confidence story is rejected and a
  low-confidence one accepted.

Running these scenarios against Claude is part of the evaluation run, #239.
