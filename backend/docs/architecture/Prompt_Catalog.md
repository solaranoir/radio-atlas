# Prompt Catalog

Every prompt template Radio Atlas ships, with what it is for, what it takes,
what it returns, and its history. The format and rules are in
[Prompt Templates](Prompt_Templates.md). Templates live in
`backend/app/ai/prompts/templates/`, and `selection.toml` says which version
each feature uses.

A test (`tests/unit/ai/prompts/test_catalog.py`) fails if a shipped template
version, or a selected purpose, is missing from this catalog, or if a
version's hash here doesn't match the file.

## Templates

| Template | Purpose | Selected | Used by |
| --- | --- | --- | --- |
| [`qso_story`](#qso_story) | `qso_story` | `qso_story@1` | QSO Story generation (Epic 4) |

## qso_story

Explains one radio event (an anomaly, a time window or a path) to a general
audience in three short sections, citing the evidence for every fact about
the event.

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

- The prompt asks for "at most 12 words" and "one to three sentences"; the model may miss these, and the checks in Epic 4 reject rather than repair.
- The `subject` line is written by code that doesn't exist until Story 4.2.
- The [QSO Story Contract](QSO_Story_Contract.md) (Story 4.1) uses this structure unchanged; a test keeps `StoryOutput` and this schema in step.

### History

| Version | Hash | Date | Changes |
| --- | --- | --- | --- |
| `qso_story@1` | `90af2e3736b0` | 2026-12-06 | First version (Story 3.3) |
