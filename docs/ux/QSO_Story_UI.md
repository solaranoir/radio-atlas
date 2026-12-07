# QSO Story Panel

Phase 4 Story 8.3. How a visitor reads a QSO Story: an explanation of one
anomaly written by AI from evidence Radio Atlas measured, served by the
[QSO Story API](../../backend/docs/api/QSO_Story_API.md).

## Opening a story

Every anomaly popover, both on the globe and on the timeline, has an
**Explain this** button for each event. It closes the popover and opens the
story panel, a drawer on the right edge of the window. Close or Escape
dismisses it and returns focus to the chip or marker that opened the
popover.

## Layout

```text
┌ Story: 10m FT8 ─────────────────────────── [Close] ┐
│ ┌──────────────────────────────────────────────┐   │
│ │ [AI] Written by claude-haiku-5-5 from the    │   │
│ │      evidence below · Medium confidence      │   │
│ │ 10m FT8 opened far beyond its usual level    │   │
│ │ WHAT WAS OBSERVED                            │   │
│ │ 10m FT8 had 2,410 reports … [1]              │   │
│ │ WHAT MAY EXPLAIN IT                          │   │
│ │ Solar flux was 182 that day. [2] …           │   │
│ │ BACKGROUND                                   │   │
│ │ Limits: …                                    │   │
│ │ [Write a new story] [Flag a problem]         │   │
│ └──────────────────────────────────────────────┘   │
│ Observed evidence                                  │
│ Measured by Radio Atlas, not written by AI.        │
│ [1] 10m FT8 had 2,410 reports, 01:00–02:00 UTC.    │
│ [2] Solar flux was 182 on Nov 29.     (open)       │
│     solar flux: 182 sfu                            │
│     window · source · [Replay from …]              │
│ Not available: …                                   │
└────────────────────────────────────────────────────┘
```

- **AI text is kept apart from measured evidence (ADR-004).** The story
  sits on a tinted card with an "AI" badge and names the model. The
  evidence sits below on the plain surface, labelled "Measured by Radio
  Atlas, not written by AI".
- **Confidence is shown in words** ("Medium confidence") beside the badge,
  never by colour alone.
- **Limits** are always shown when the story states them.

## Citations and evidence navigation

- Each sentence ends with numbered markers, one per piece of evidence that
  supports it. The numbers match the evidence list.
- Selecting a marker opens that evidence item and moves focus to it, so
  keyboard and screen reader users land on it too.
- An open evidence item shows its confidence, metrics (with the typical
  value when there is one), time window and source (hourly totals,
  statistics, the anomaly detector or raw reports).
- **Replay from …** appears when the raw reports are still retained and the
  panel was opened from the timeline. It moves replay to the evidence's
  start time. When reports have aged out, the item says the summary is the
  record.

## When there's no new story

| API `status` | Shown |
| --- | --- |
| `generated`, `cached` | The story and its evidence |
| `previous` | The API's `message` above the older story |
| `unavailable` | The API's `message`, then the evidence on its own, with gaps; no AI card |
| Error (for example `503` while stories are off) | A message in words with **Retry** |

While the request is in flight the panel says "Writing the story from the
evidence… this can take a few seconds."

## Regenerate and flag

- **Write a new story** asks for a new story (`regenerate: true`). The
  API limits this per visitor and per event; past the limit it serves the
  existing story with its reason.
- **Flag a problem** opens a short form: a category (wrong, unclear, not
  useful, offensive, something else) and optional details of up to 500
  characters. It sends a flag to the human review queue
  ([Review Workflow](../../backend/docs/architecture/Review_Workflow.md)).
  The API's thanks replaces the form and takes focus.

## Tests

- **Component tests:** `src/stories/StoryPanel.test.tsx`.
- **Integration tests:** `src/anomalies/GlobeAnomalyOverlay.test.tsx` and
  `src/timeline/TimelineScrubber.test.tsx`.
- **End to end:** `tests/e2e/stories.e2e.spec.ts`, which covers
  citation-to-evidence navigation, flags, replay from evidence, and the
  error state.
