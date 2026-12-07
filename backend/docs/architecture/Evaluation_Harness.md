# Evaluation Harness

Phase 4 Story 7.2. Code: `app/ai/evaluation/harness.py` and `harness_cli.py`. Results are stored in the `evaluation_results` table.

The harness scores AI outputs against the rubric's **automatic** criteria ([Evaluation_Rubric.md](Evaluation_Rubric.md)). It stores the results and sends anything that doesn't pass to the review queue ([Review_Workflow.md](Review_Workflow.md)). It never calls a model (ADR-011): every check is a rule in code. Model-judged criteria come with the paid evaluation (#239).

## What it scores

### QSO Stories

| Criterion | How |
| --- | --- |
| `story.contract` (critical) | `check_story`: sections, citations, lengths, and confidence no higher than the evidence |
| `story.facts_grounded` (critical) | `ground`: every number, time and date must be in the evidence the section cites |

These are the same checks a story passed when it was generated. Re-running them catches stories made under older rules, or stored some other way. A story whose citations point outside its evidence can't be grounded, so it scores 0 on both criteria.

### Recorded outputs

A recorded output is a model's raw reply, kept with the evidence it was shown. It's scored the same way as a stored story. A reply that isn't valid story JSON scores 0 on both criteria.

This is how template versions are compared without paying for each attempt:
1. Record outputs once, from the mock provider, a local model or the paid run in #239.
2. Score them here as often as needed.

The file format is JSON Lines, one object per line:

```json
{"ref": "r1", "template": "qso_story@2", "model": "claude-haiku-5-5", "bundle": {...}, "output": "<the reply exactly as returned>"}
```

Recorded outputs were never shown to anyone, so they aren't sent to the review queue.

### Forecasts

Forecasts are scored from a backtest (Story 5.4, `app/forecast/backtest.py`) against what happened. Each model gets one evaluation, with `ref` set to `model@version`.

| Criterion | Measure | Levels |
| --- | --- | --- |
| `forecast.skill` (critical) | `1 - Brier / Brier(persistence)` on the same hours | 0 at or below 0; 1 below 0.15; 2 at 0.15 or more |
| `forecast.reliability` | Expected calibration error: the hour-weighted gap between the stated probability and the opening rate, over 10 bins | 2 at or below 0.05; 1 at or below 0.10; 0 above that |
| `forecast.range_coverage` | The gap between how often the ranges held the outcome and the coverage they stated | 2 within 5 points; 1 within 10; 0 beyond that |
| `forecast.confidence_ordered` | Brier gets worse from high to medium to low confidence | 1 if it does; 0 if not |

A criterion the backtest can't measure is left unscored rather than guessed. That happens when:
- there's no persistence model to compare with;
- the forecast gives no activity ranges;
- fewer than two confidence levels have at least 30 hours.

Persistence is the reference model: skill is measured against it, so it has no skill score of its own. It's scored on the other criteria and reported like any model, marked "reference model", but it's **never queued for review**. It isn't served, and a reviewer can't change it. On the exported production rollups (2026-12-07) it fails on calibration (error 0.151), which is expected of a yardstick. Without this rule it would be queued on every run.

## Verdicts

Every run requires only the automatic criteria (`required=("automatic",)`), so an output can pass without a person scoring it. The verdict rules are the rubric's own:
- a critical criterion at 0 is a `fail`;
- any other 0, or a low overall score, is a `review`.

When a run escalates, `fail` and `review` outputs go to `ReviewQueue.escalate`. A critical failure goes to the top of the queue. The code's scores are attached, with scorer `code`, so the reviewer sees why it was queued.

A nightly `stories` run skips stories already evaluated under the current rubric version. Without that, a story a reviewer decided to keep would be queued again every night. `--again` scores them anyway.

## Regression scoring across versions

`compare(results, baseline, candidate)` summarizes each version: outputs, verdicts, pass rate, mean score and each criterion's mean. It also matches outputs the two versions produced from the same evidence (the bundle fingerprint for stories, the model name for forecasts). The candidate counts as a **regression** if any of these holds:

- its pass rate is more than 5 points lower;
- a critical criterion's mean score is more than 0.05 lower;
- an output that passed under the baseline fails under the candidate on the same evidence.

The third rule catches one newly ungrounded story, even when overall rates stay within tolerance. When a version has several results for the same evidence, the latest one is compared.

## Storage

`evaluation_results` holds one row per output per run:
- the run id, the output kind and its `ref`;
- the subject it's matched on, and the version;
- the rubric version, verdict and score;
- the criterion scores, missing criteria and reasons;
- the measurements behind the scores (`metrics`: model, Brier, skill, calibration error, coverage).

That's a few rows a day, so there's no retention limit. The table has indexes on version, ref and run.

## Running it

```sh
python -m app.ai.evaluation.harness_cli stories                 # new stored stories; queue failures
python -m app.ai.evaluation.harness_cli stories --no-escalate   # report only
python -m app.ai.evaluation.harness_cli recorded replies.jsonl  # score recorded outputs
python -m app.ai.evaluation.harness_cli forecasts --csv-dir ~/radio-atlas-export
python -m app.ai.evaluation.harness_cli compare qso_story@1 qso_story@2
```

- `compare` exits with 1 on a regression, so it can gate a template change, and with 2 if a version has no results.
- `forecasts` runs the backtest on exported rollups, the same input as `app.forecast.backtest`, using the last 14 days by default.
- Commands that need the database use the configured database URL. Run them where that is already set; the URL is never passed on the command line.

## Running it on Render

- **Where:** `stories` and `compare` run in the API service's Shell: in the Render Dashboard, open **radio-atlas-api** and then the **Shell** tab.
- **Why there:**
  - The service already has `RADIO_ATLAS_DATABASE_URL` set, so the database URL never leaves Render.
  - The table exists once a deploy's `alembic upgrade head` has run.
- **Directory:** the shell opens in `/code`, the image's working directory, which is where the command must run.
- **Memory:** it shares the API's 512 MB instance. A run reads stored stories one query at a time and is light, but don't run it while a backfill is going.

```sh
python -m app.ai.evaluation.harness_cli stories --no-escalate   # a first, report-only look
python -m app.ai.evaluation.harness_cli stories                 # store results; queue failures
```

`forecasts` isn't run on Render: it reads exported CSV rollups, which aren't on the instance. Run it locally on an export.

## What comes next

- **Story 7.4:** more tests of the scoring and of the review queue.
- **#239:** regression scoring on real Claude Haiku 5.5 outputs. Record the outputs of each template version, then run `recorded` and `compare`.

## Tests

| Test file | What it covers |
| --- | --- |
| `tests/unit/ai/evaluation/test_harness.py` | Story and recorded-output scoring (good, ungrounded, contract break, citations outside the evidence, not JSON); forecast levels at each threshold; calibration error; confidence ordering and thin levels; the reference model; version summaries; regression rules and tolerance; the report |
| `tests/integration/ai/test_evaluation_harness.py` (Postgres) | Runs that store and escalate; withdrawn stories left out; already-evaluated stories skipped; template filters; recorded outputs never queued; forecast runs; the command line, including the regression exit code |
