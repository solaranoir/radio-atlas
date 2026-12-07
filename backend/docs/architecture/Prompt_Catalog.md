# Prompt Catalog

Every prompt template Radio Atlas ships, with what it is for, what it takes,
what it returns, and its history. The format and rules are in
[Prompt Templates](Prompt_Templates.md). Templates live in
`backend/app/ai/prompts/templates/`, and `selection.toml` says which version
each feature uses.

A test (`tests/unit/ai/prompts/test_catalog.py`) fails if a shipped template
version, or a selected purpose, is missing from this catalog, if a
version's hash here doesn't match the file, or if a template's section
lacks its consumers or its known limitations.

**Status (Story 9.2, reviewed 2026-12-07).** `qso_story@1` is the only
shipped template, and QSO Stories are the only feature that calls a model.
Forecasts are statistical and use no prompt
([Forecast Engine](Forecast_Engine.md)). `qso_story_example` under
`tests/unit/ai/prompts/fixtures/` is a test fixture, never shipped.

## Templates

| Template | Purpose | Selected | Used by |
| --- | --- | --- | --- |
| [`qso_story`](#qso_story) | `qso_story` | `qso_story@1` | [QSO Stories](QSO_Story_Contract.md), served by the [QSO Story API](../api/QSO_Story_API.md) |

## qso_story

Explains one radio event (an anomaly, a time window or a path) to a general
audience in three short sections, citing the evidence for every fact about
the event.

### Used by

| Consumer | Where | What it relies on |
| --- | --- | --- |
| Generation | `QSOStoryService.story_for` (`app/ai/stories/service.py`) | Renders the selected version with `describe_subject` and the ranked bundle; parses the output as `StoryOutput` |
| API | `POST /api/v1/qso-stories` ([QSO Story API](../api/QSO_Story_API.md)) | The stored story's sections, citations and confidence |
| Contract checks | `story_check` and `check_story` ([QSO Story Contract](QSO_Story_Contract.md#rules-checked-in-code)) | The output schema, section order and length limits |
| Grounding | `ground` and `REVISION_REQUEST` ([Grounding](QSO_Story_Contract.md#grounding)) | Numbers, times and dates copied from the evidence, never rounded |
| Caching | `qso_stories` lookup by event, template version and model | A new version is a cache miss: stories regenerate on demand, not in bulk |
| Evaluation and review | [Evaluation Rubric](Evaluation_Rubric.md) `story.*` criteria; [Human Review Workflow](Review_Workflow.md) | Stories are scored and reviewed against the version that wrote them (`provenance.template`) |
| Logs and usage | `ai_request` records and `ai_usage_days` (feature `qso_story`) ([AI Provider Contract](AI_Provider_Contract.md#logs)) | `template` and `template_hash` on every call |
| Selection | `selection.toml`, overridden by `RADIO_ATLAS_AI_PROMPTS` | Switching versions needs no code change |

### Inputs

| Variable | Type | Description |
| --- | --- | --- |
| `subject` | `text`, at most 300 characters | One line describing the event, written by code from the bundle's subject: band, mode, stations and window in UTC |
| `evidence` | `evidence` | The ranked `EvidenceBundle` (at most 40 items), rendered as numbered items `[1]`…`[n]` with anything that was not found |

The system prompt is fixed. The visitor's own text never reaches this
prompt.

### Output

JSON, sent to the model as a structured-output schema:

| Field | Meaning |
| --- | --- |
| `headline` | At most 12 words |
| `sections` | Exactly three, in order: `observation` (what was measured), `explanation` (the likely cause), `context` (how unusual it was and what it means for a listener). Each has `kind`, `text` (one to three sentences) and `citations` (evidence numbers) |
| `confidence` | `high`, `medium` or `low`; never above the evidence it relies on, and `low` if key evidence was not found |
| `enough_evidence` | `false` when the evidence can't support an explanation; the explanation then says what is missing |
| `limitations` | One sentence on what the evidence can't show, or empty |

Citation `n` is evidence item `n` in the prompt: `RenderedPrompt.evidence_ids[n - 1]`.

### Constraints

- **Grounding (ADR-004).** Every sentence about the event cites evidence; numbers, times, bands and stations come only from the evidence. General concepts may be explained without a citation but can't carry facts about the event. Mechanisms are named only when supported, with "likely" unless shown directly. Missing evidence is stated, not guessed.
- **Safety.** Plain text only: no links, markdown, HTML or email addresses (also enforced by the Story 2.3 output checks). Evidence is fenced as data.
- **Checked in code, not by the schema.** The schema uses only `type`, `properties`, `required`, `enum`, `items` and `additionalProperties`, the subset structured outputs is sure to accept. Headline length, the three sections in order, sentence counts, citations that exist in the bundle, and confidence against cited evidence are checked after generation by `check_story` ([QSO Story Contract](QSO_Story_Contract.md)); whether claims are supported is Story 4.3.
- **Cost (ADR-011).** `max_tokens` is 2,000. Claude Haiku 5.5 thinks before answering at the configured effort (default `low`), and thinking counts toward `max_tokens`; a story itself is about 300 tokens. A full 40-item bundle renders to about 12,000 characters, roughly 3,000 input tokens (the guard's cautious estimate is about 4,250). The guard's worst-case charge is about $0.0015 per attempt, so the $2 budget covers at least 1,300 attempts a day, and more once charges are settled to real usage.
- **Untested against the live API.** Whether Haiku 5.5 follows this prompt well is measured in the paid run (#239) and by the evaluation harness (Epic 7).

### Revision message

When a story states facts that aren't in the evidence it cites, the service
sends one follow-up in the same conversation (`REVISION_REQUEST` in
`app/ai/stories/grounding.py`). It lists each problem and asks for a rewrite
using only numbers, times and dates from the evidence, citing every item a
section relies on, in the same JSON shape. It is not a separate template:
it carries no data of its own beyond the problem list, and it is covered by
the service tests. See [QSO Story Contract](QSO_Story_Contract.md#grounding).

### Known limitations

- **Untested against the live model.** Whether Claude Haiku 5.5 follows
  this prompt well, and how often it needs the revision, is measured in
  the paid evaluation (#239). Until then every result comes from the mock
  provider and recorded responses.
- **Length limits are rejected, not repaired.** The prompt asks for at
  most 12 words and one to three sentences per section; `check_story`
  allows some slack (16 words, 4 sentences) and rejects beyond it, which
  costs the call.
- **Only numbers, times and dates are checked in code.** Claims in words
  ("rose sharply", "unusual") and causes are judged by reviewers and,
  later, a model judge (rubric criteria `story.claims_supported` and
  `story.causes_hedged`).
- **No rounding.** "About 40,000" for 41,230 fails grounding by design.
  Stories quote exact figures, which can read stiffly; a revision is spent
  when the model rounds.
- **The context section may use small whole numbers (0 to 10)** for general
  scales such as Kp without citing them. A wrong scale fact in that range
  isn't caught in code.
- **Bounded evidence.** At most 40 items (about 3,000 input tokens). Events
  with more relevant facts are explained from the highest-ranked ones; the
  rest are not mentioned.
- **Thinking shares `max_tokens`.** Haiku 5.5's thinking counts toward the
  2,000-token limit; a long think can truncate the answer, which is
  rejected (`output_rejected`), not retried.
- **English only,** written for licensed amateurs who aren't propagation
  experts.
- **The subject line is one sanitised line** (`describe_subject`,
  at most 300 characters; callsigns reduced to callsign characters), so
  visitor text never reaches the prompt.

### History

| Version | Hash | Date | Changes |
| --- | --- | --- | --- |
| `qso_story@1` | `90af2e3736b0` | 2026-12-06 | First version (Story 3.3) |
