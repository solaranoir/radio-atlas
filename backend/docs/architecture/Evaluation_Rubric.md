# Evaluation Rubric

Phase 4 Story 7.1, `app/ai/evaluation/rubric.py`. Version `rubric-v1`.

What a good QSO Story and a good forecast are, written down so they can be
scored the same way every time: by code where a check needs no model, by a
reviewer ([Story 7.3](#how-the-rubric-is-used)), and later by a model judge
in the paid end-of-phase evaluation (#239).

## Decision record

| Question | Decision | Why |
| --- | --- | --- |
| Where the rubric lives | In code, as data. This document embeds its tables, and a test keeps them identical | Scores, reviews and reports all name criteria by id; a rubric that exists only in prose drifts from what is scored |
| Scales | Pass/fail for checks with one right answer; 0–2 for judgement calls | Three levels are enough for reviewers to agree on. Finer scales add noise, not information |
| Combining scores | A weighted mean of each score as a share of its top level | Simple and explainable. Weights mark what matters most: groundedness and calibration |
| Critical criteria | Scoring 0 on one fails the output whatever else it scores | A fluent story with an invented number is worse than a dull accurate one |
| Versions | Any change to a criterion, scale, weight or threshold is a new version | Evaluations name the version they used, so scores stay comparable |
| Model judges | Defined now, not required until #239 | No paid calls in development (ADR-011) |

## Dimensions

- **Groundedness (stories):** everything the story says is supported by the
  evidence it cites. Numbers, times and dates are checked in code (the
  [grounding check](QSO_Story_Contract.md#grounding)); claims in words,
  causes and limitations need a reader.
- **Clarity:** a licensed amateur who isn't a propagation expert can follow
  it. For forecasts, the words around the numbers (the opening description,
  method notes, confidence reasons) say what the numbers mean.
- **Usefulness:** it says what happened and why, or when to listen, and
  when it can't, it says so honestly.
- **Calibration (forecasts):** stated probabilities and ranges match what
  happens, measured by [backtests](Forecast_Engine.md#backtests) against
  outcomes. A forecast is judged as a model over many hours, not one hour
  at a time: one hour can't show whether 70% meant 70%.

## Criteria

### QSO Stories

| Criterion | Dimension | Question | Method | Weight | Levels |
| --- | --- | --- | --- | --- | --- |
| `story.facts_grounded` (critical) | groundedness | Is every number, time and date in the evidence the section cites? | automatic | 2 | 0: A fact is missing from the evidence it cites<br>1: Every fact is in its evidence |
| `story.contract` (critical) | groundedness | Does the story meet the contract's rules (sections, citations, lengths, confidence no higher than its evidence)? | automatic | 1 | 0: It breaks a rule<br>1: It meets every rule |
| `story.claims_supported` (critical) | groundedness | Are the claims that aren't numbers (rose, fell, unusual, widespread) supported by what each section cites? | human | 2 | 0: A claim contradicts or goes beyond its evidence<br>1: A claim is stronger than its evidence, but not wrong<br>2: Every claim is supported |
| `story.causes_hedged` | groundedness | Are causes given as likely, not certain, and consistent with the evidence (no storm blamed when Kp was quiet)? | human | 1 | 0: A cause is stated as fact, or contradicts the evidence<br>1: A cause is plausible but stated too firmly<br>2: Causes are hedged and consistent |
| `story.limitations_honest` | groundedness | Do the limitations and confidence own up to gaps in the evidence? | human | 1 | 0: Gaps are hidden, or confidence is higher than the evidence allows<br>1: Gaps are mentioned vaguely<br>2: Gaps are stated plainly and confidence matches |
| `story.headline_clear` | clarity | Does the headline say what happened, on which band, in plain words? | human | 1 | 0: Vague, misleading or sensational<br>1: Accurate but vague<br>2: Specific and plain |
| `story.plain_language` | clarity | Could a licensed amateur who isn't a propagation expert follow it? | human | 1 | 0: Jargon or numbers get in the way<br>1: Mostly clear, with an unexplained term or two<br>2: Clear throughout; terms explained where needed |
| `story.what_and_why` | usefulness | Does it say what happened and the most likely reason? | human | 1.5 | 0: Neither is clear<br>1: One of the two<br>2: Both, in that order |
| `story.operating_value` | usefulness | Would it help an operator decide when or where to listen or call? | human | 1 | 0: No<br>1: Indirectly<br>2: Yes |

### Forecasts

| Criterion | Dimension | Question | Method | Weight | Levels |
| --- | --- | --- | --- | --- | --- |
| `forecast.skill` (critical) | calibration | Does the model's Brier score beat persistence on the same hours? | automatic | 2 | 0: No better than persistence (skill at most 0)<br>1: Better (skill above 0, under 0.15)<br>2: Clearly better (skill at least 0.15) |
| `forecast.reliability` | calibration | Do stated probabilities match how often the band opened (expected calibration error)? | automatic | 2 | 0: Error above 0.10<br>1: Error from 0.05 to 0.10<br>2: Error at most 0.05 |
| `forecast.range_coverage` | calibration | Do activity ranges contain the outcome as often as they state? | automatic | 1 | 0: Off by more than 10 points<br>1: Off by 5 to 10 points<br>2: Within 5 points |
| `forecast.confidence_ordered` | calibration | Are high-confidence hours more accurate than medium, and medium than low? | automatic | 1 | 0: A lower level scores better<br>1: Brier worsens from high to low |
| `forecast.explained` | clarity | Do the opening description, method notes and confidence reasons say what the numbers mean, in plain words? | human | 1 | 0: No<br>1: Partly<br>2: Yes |
| `forecast.honest_refusals` | usefulness | When there's no forecast, does the message say why and what would change it? | human | 1 | 0: No reason given<br>1: A reason, but not what would change it<br>2: Both |

The forecast calibration levels match what Story 5.4's backtest reports:
skill against persistence, the reliability table as an expected
calibration error (the hour-weighted mean distance between stated and
observed frequency), range coverage against stated coverage, and Brier by
confidence level. On the 2026-12-06 production backtest the baseline
scores 2 on skill (+0.26), 2 on reliability, 1 on range coverage (91%
against 84% stated), and passes the confidence ordering.

## Verdicts

`evaluate(output, scores)` combines the scores given for one output:

| Verdict | When |
| --- | --- |
| `fail` | A critical criterion scored 0, or the overall score is below 0.5 |
| `review` | Any criterion scored 0, even with others unscored; or everything required is scored and the overall score is below 0.75 |
| `pass` | Every required criterion is scored and the overall score is at least 0.75 |
| `incomplete` | Required criteria are unscored, and nothing so far fails |

- **Required criteria:** automatic and human criteria are required by
  default. A nightly automated report can require only the automatic
  ones.
- **Repeated scores:** a criterion scored twice keeps its latest score (a
  second reviewer's, for example).
- **Reasons:** each evaluation lists the criteria that scored 0, with the
  meaning of that level, and the overall score when it decided the
  verdict.
- **By dimension:** `by_dimension` breaks the overall score down by
  dimension for reports.

## How the rubric is used

- **Automated evaluation (Story 7.2):** fills in the automatic criteria.
  For stories it runs the contract and grounding checks; for forecasts it
  runs backtests against outcomes. Results are stored as
  `CriterionScore`s with scorer `code`. See
  [Evaluation_Harness.md](Evaluation_Harness.md).
- **Human review (Story 7.3):** reviewers score the human criteria for
  outputs that need a person: a `review` or `fail` verdict, a
  visitor-flagged story, or a sample. Their notes are kept with the
  score.
- **The paid evaluation (#239):** model-judged criteria, and regression
  scoring across prompt template versions on real outputs.

## Tests

`tests/unit/ai/evaluation/test_rubric.py` covers:
- **Coverage:** every dimension the story asks for is present, and fact
  groundedness is automatic and critical.
- **Verdicts:** pass, critical failure, review on a zero or a middling
  score, fail on a low score, incomplete until a person reviews, and
  nothing scored.
- **Scoring:** later scores replacing earlier ones, scores outside the
  scale or rubric rejected, weights and dimension breakdowns.
- **Definitions:** malformed levels and duplicate ids are rejected.
- **This document:** its criteria tables match `render()`.
