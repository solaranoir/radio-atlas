# Human Review Workflow

Phase 4 Story 7.3, `app/ai/evaluation/review.py`. Flagged and low-scoring
AI outputs are reviewed by a person, scored against the
[evaluation rubric](Evaluation_Rubric.md), annotated, and either kept or
withdrawn. No step makes a model call.

## Decision record

| Question | Decision | Why |
| --- | --- | --- |
| Who reviews | The project owner, from a terminal (`review_cli`) | There are no user accounts or admin API. Reviewing needs database access, so there's no new way in to secure |
| How visitors take part | A flag on a story: a category and an optional comment | Visitors see stories, so they are the best source of what's wrong with them. Scores are left to reviewers |
| What escalation does | Puts the output higher in the queue | A person decides what happens to it; nothing is hidden automatically on a code check or a flag alone |
| What withdrawal does | The story is never served, reused or returned by id again | A story that fails review shouldn't stay up. Withdrawal is recorded, not a delete, so the review history keeps what was wrong |
| What is reviewed for forecasts | A model version, not single forecasts | Calibration is a property of many hours (see the rubric). A forecast can't be withdrawn; a bad model is fixed in code |

## The queue

Each output has at most one open **review item**. An item's reasons say
how it got there, and its priority (0 is most urgent) is the most urgent
of its reasons:

| Reason | Priority | How |
| --- | --- | --- |
| `critical_failure` | 0 | An automatic evaluation scored a critical criterion 0 (`ReviewQueue.escalate`) |
| `visitor_flag` with 3 `wrong` flags, or one `offensive` | 0 | Visitors |
| `low_score` | 1 | Any other automatic evaluation that came out `fail` or `review` |
| `visitor_flag` | 2 | A visitor flagged the story |
| `manual` | 2 | Queued by hand |
| `sample` | 3 | `review_cli sample` picks unreviewed settled stories at random, so reviews also cover outputs nobody complained about |

The queue lists open items by priority, then by number of flags, then
oldest first. A reviewer's score that puts a critical criterion at 0
moves the item to priority 0.

## Reviewing

```text
python -m app.ai.evaluation.review_cli list
python -m app.ai.evaluation.review_cli show 3f2a9c1e
python -m app.ai.evaluation.review_cli score 3f2a9c1e --reviewer kelly \
    --set story.claims_supported=2 --set story.causes_hedged=1 \
    --comment "Hedged, but the headline overstates it"
python -m app.ai.evaluation.review_cli resolve 3f2a9c1e --reviewer kelly --outcome kept
python -m app.ai.evaluation.review_cli sample --stories 5
```

Run it where the database URL is configured, as for other `app` commands.
Items can be named by any unique prefix of their id.

- **`show`:** prints the story (headline, sections, limitations,
  confidence, model and template). It then lists every rubric criterion
  with its method, any score given and by whom, and its question. After
  that come the current verdict and its reasons, the visitors' flags, and
  the item's history.
- **`score`:** records the reviewer's scores and comment as one
  annotation, then recomputes the verdict from every score so far.
  - **Overrides:** a reviewer's score for a criterion replaces earlier
    ones, including the code's. A false alarm from an automatic check
    can be overridden, and both scores stay in the history.
  - **Checks:** scores are checked against the rubric before anything is
    stored.
  - **Comments:** a comment on its own is fine.
- **`resolve`:** closes the item as `kept` or `withdrawn`, with an
  optional note. Withdrawing sets `qso_stories.withdrawn_at`, and then:
  - the story is no longer served or reused, and `GET /qso-stories/{id}`
    returns 404;
  - visitors can no longer flag it;
  - the next request for the same event generates a new story. That is a
    paid call when stories are enabled, within the usual budget and rate
    limits.

Once an item is resolved, the same output can be queued again (for
example, flagged again after being kept).

## Storage

`e7c4a9b2d1f6_add_review_workflow`:

| Table | Holds |
| --- | --- |
| `review_items` | One row per review: the output (`qso_story` with its story id, or `forecast` with a model version), status, priority, reasons, rubric version, latest verdict and score, and the outcome, who resolved it and when |
| `review_annotations` | Each escalation, score, comment and resolution, with the reviewer (`code` for automatic scores) and the scores as rubric `CriterionScore`s |
| `review_flags` | Visitors' flags: category, comment (at most 500 characters) and the salted visitor hash, one per visitor per item. No IP addresses |
| `qso_stories.withdrawn_at` | When a story was withdrawn |

The tables hold a few rows per reviewed output, so their size is
negligible next to the rollups.

## Flags from visitors

`POST /api/v1/qso-stories/{id}/flags`, documented in the
[QSO Story API](../api/QSO_Story_API.md#flag-a-story). It is off whenever
stories are off.

## What comes next

- **Story 7.2 (done):** the automated evaluation harness calls
  `ReviewQueue.escalate` with its evaluations
  ([Evaluation_Harness.md](Evaluation_Harness.md)).
- **#239:** the paid evaluation adds model-judged scores, recorded the
  same way with the judge as scorer.

## Tests

`tests/integration/ai/test_review_workflow.py`, on Postgres:
- **Escalation:** escalation by severity, and passing evaluations not
  queued.
- **Flags:**
  - one flag per visitor;
  - urgent flags;
  - flags only on stories being served.
- **Scoring:** reviewer scores overriding code, and bad scores rejected
  before anything is stored.
- **Resolution:** withdrawal hiding a story from the repository, and
  forecasts that can't be withdrawn.
- **Tools:** the whole CLI workflow, and the flag endpoint (202, ignored
  duplicates, 422s, 404, off when stories are off).
