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
| `observation` | At least one item: it reports measurements |
| `explanation` | At least one item, unless `enough_evidence` is false; it then says what is missing |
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

## What later stories add

| Story | Adds |
| --- | --- |
| 4.2 | Building the bundle and subject line, rendering, calling the guard with `story_check`, storing stories and serving cached ones by `cache_key` |
| 4.3 | Grounding checks (numbers in the text must appear in what the section cites), retry on ungrounded claims, and the fallback when evidence is insufficient or the model is unavailable |
| 4.4 | The API, with evidence expansion and regeneration |

## Tests

`tests/unit/ai/stories/test_story_contract.py` checks that `StoryOutput`
matches the shipped `qso_story` schema field for field, schema problems
(missing and extra fields, invalid JSON), citation resolution and
de-duplication, the round trip through JSON, refusal to resolve against
other evidence, every structure rule, confidence against cited evidence,
the insufficient-evidence and empty-bundle cases, sentence counting, use as
a guard check, the cache key, and provenance validation.
