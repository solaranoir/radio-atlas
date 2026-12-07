# Forecast UI Design

Phase 4 Story 8.1. How forecasts from the
[Forecast API](../../backend/docs/api/Forecast_API.md) are shown, so that a
visitor can tell at a glance **which bands will be open, when, and how sure
we are**. Story 8.2 builds it; this document is the reference it is built
and reviewed against. The wireframes are functional layouts, not
pixel-accurate.

## What a visitor needs

| Question | Answer on screen |
| --- | --- |
| Which bands will be open in the next day? | The overview grid: one row per band, one cell per hour |
| When is my band best? | The "best hours" line on each row, and the band's detail chart |
| How sure is that? | A confidence strip under every hour, and the reasons in the tooltip |
| How busy will it be? | The detail chart's expected reports, with its range and the "open" threshold |
| When will a station be on? | Station lookup: the same detail layout for one callsign |
| Why is there no forecast? | The API's own message, in place of the row |

"Open" always means what the API says it means for that band
(`opening_description`, for example "10m FT8 is open in an hour with at
least 30,560 reports (25% of its typical daily peak)"). The UI shows that
sentence and never invents its own threshold.

## Layout

A third view, **Forecasts** (`#/forecasts`), beside Globe and Statistics in
the header navigation, sharing the statistics dashboard's dark surface,
type and spacing.

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│ SolaraSphere / Radio Atlas                      Globe  Statistics  Forecasts│
├─────────────────────────────────────────────────────────────────────────────┤
│ Forecasts                                                                   │
│ Next 24 hours from 11:00 UTC · data through 10:00 UTC · updated hourly      │
│                                                                             │
│ ┌ Controls (one row) ─────────────────────────────────────────────────────┐ │
│ │ Horizon [6h][12h][24h][48h]   Bands [20m][17m][15m][12m][10m]   Mode ▾ │ │
│ │ Station [ K1ABC        ] [Sender ▾] [Look up]                           │ │
│ └─────────────────────────────────────────────────────────────────────────┘ │
│                                                                             │
│ ┌ Overview ───────────────────────────────────────────────────────────────┐ │
│ │        11 12 13 14 15 16 17 18 19 20 21 22 23 00 01 02 ... 10  UTC      │ │
│ │ 20m  ▓▓ ▓▓ ▓▓ ██ ██ ██ ██ ██ ▓▓ ▓▓ ▒▒ ▒▒ ░░ ░░ ░░ ░░ ... ▒▒  Best 14–18│ │
│ │      ━━ ━━ ━━ ━━ ━━ ━━ ━━ ━━ ┄┄ ┄┄ ┄┄ ┄┄                                │ │
│ │ 17m  ▒▒ ▓▓ ██ ██ ██ ██ ▓▓ ▒▒ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ... ░░  Best 13–16│ │
│ │ ...                                                                     │ │
│ │ 10m  ░░ ▒▒ ▓▓ ▓▓ ▓▓ ▒▒ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ... ░░  Likely 13–15│ │
│ │ 160m No forecast: No reports for 160m FT8 in the 30 days before ...    │ │
│ │                                                                         │ │
│ │ Chance of opening  0% ░░▒▒▓▓██ 100%    Confidence ━ high ┄ medium · low │ │
│ └─────────────────────────────────────────────────────────────────────────┘ │
│                                                                             │
│ ┌ 10m FT8 (selected row) ─────────────────────────────────────────────────┐ │
│ │ 10m FT8 is open in an hour with at least 30,560 reports (25% of its     │ │
│ │ typical daily peak).                                                    │ │
│ │                                                                         │ │
│ │ Chance of opening, by hour                                              │ │
│ │ 100% ┤        ▆ ▇ ▇ ▆                                                   │ │
│ │  50% ┼ - - ▃ ▅ - - - - ▅ ▃ - - - - - - - - - - - - - - - (50%)         │ │
│ │   0% ┴ ▁ ▂ ─────────────────── ▂ ▁ ▁ ▁ ▁ ▁ ▁ ▁ ▁ ▁ ▁ ▁ ▁ ▁ ▁            │ │
│ │      ━ ━ ━ ━ ━ ━ ━ ━ ┄ ┄ ┄ ┄ · · · · ·        (confidence strip)        │ │
│ │                                                                         │ │
│ │ Expected reports, with range                                            │ │
│ │ 120k ┤        ╭───╮   ░ range (84% of outcomes)                         │ │
│ │  30k ┼ - - - -│- -│- - - - - - - - - - -  "open" threshold             │ │
│ │    0 ┴ ───────╯   ╰──────────────────────                              │ │
│ │                                                                         │ │
│ │ How this was made: same hour on each of the last 28 days, recent days   │ │
│ │ counting more. Model seasonal-baseline-v3 · issued 10:20 UTC            │ │
│ └─────────────────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────┘
```

On narrow screens (under 720px) the overview scrolls horizontally with the
band column pinned, the controls wrap onto two rows, and the detail charts
stack at full width.

## The overview grid

The at-a-glance view: a heatmap, because the job is comparing one
magnitude (chance of opening) across two ordered dimensions (band, hour).

- **Rows** are band and mode targets in band order (20m to 10m, then any
  others), never sorted by probability, so a row never moves between
  updates.
- **Columns** are UTC hours from the next whole hour, labelled every 3
  hours (every 6 at 48 hours). The local time of the first hour is shown
  in the subtitle.
- **Cell fill** is the opening probability on one sequential blue ramp
  in five steps that rises out of the chart surface: unlikely hours fade
  into the background and likely hours stand out, without the grid
  becoming a wall of colour. One hue for one magnitude: band colours are
  not used here, because colour would then mean two things. The brightest
  step stays at the level of the Statistics view's series blue, so the
  views read as one app.

  | Chance | 0–20% | 20–40% | 40–60% | 60–80% | 80–100% |
  | --- | --- | --- | --- | --- | --- |
  | Fill | `#13263b` | `#0f4a96` | `#1b64be` | `#257de0` | `#519ced` |

  The four upper steps pass the dataviz palette checker on the chart
  surface `#0b1826` as an ordinal ramp: one hue, monotone lightness,
  visible steps, and the 20–40% step at 2.08:1. The 0–20% step sits
  close to the surface (1.17:1) on purpose, because near-zero may recede
  on a magnitude scale. Its legend swatch has a hairline so the key stays
  readable, and the table view and tooltips give every value in words.
- **Cells** are at least 16 × 16 px with a 2px surface gap.
- **Confidence strip:** a 2px line in secondary ink under each cell:
  solid for high, dashed for medium, absent for low. It's a
  second channel that never changes the cell's colour, so magnitude and
  certainty can't be confused. The legend names all three.
- **Best hours:** at the row's end, the longest run of hours at 50% or
  more, as text ("Best 14–18 UTC"). If no hour reaches 50%, it shows
  "Unlikely to open" instead. When the run is mostly low confidence, it
  says "Likely" rather than "Best".
- **Unavailable targets** take a full row with the API's `message`, in
  secondary ink. There is no empty grid and no zeros.
- **Hover or focus on a cell** shows a tooltip:
  - the hour in UTC and local time;
  - the chance as a percentage;
  - the expected reports and the range;
  - the confidence level and its first reason.
- **Selecting:** clicking a row, or pressing Enter on it, selects it for
  the detail panel.
- **Legend** under the grid: the five-step ramp with its labels, and the
  three confidence line styles.

## Band colours

Wherever colour names a band, it uses the band's colour from the
Statistics view (20m blue, 17m orange, 15m aqua, 12m yellow, 10m magenta,
other bands grey), so a band looks the same on every view:

- a short line in the band's colour beside each band button and each grid
  row label, like the Statistics legend;
- **Expected reports by band**, a card below the overview: one line per
  band over the forecast hours (a band's modes summed), the forecast
  counterpart of Statistics' "Band activity over time", with a legend and
  a table;
- the detail charts, in the selected band's colour.

The heatmap cells stay on the single blue ramp: there colour means
likelihood, not band.

## The detail panel

For the selected band, or the looked-up station.

1. **What "open" means.** `opening_description`, verbatim, as the panel's
   first line.
2. **Chance of opening, by hour.** A column chart:
   - one column per hour, 0–100% on a fixed axis (never auto-scaled, so
     50% always sits in the same place);
   - a dashed 50% reference line;
   - columns in the band's own colour from the statistics palette, so a
     band looks the same here as on the Statistics view;
   - the same confidence strip under the columns;
   - a tooltip like the grid's.
3. **Expected reports, with range.** A line chart:
   - the expected reports per hour as a 2px line in the band's colour;
   - the stated range (`lower` to `upper`) as a shaded area behind it,
     labelled with its coverage ("range holds 84% of the time");
   - the opening threshold as a dashed reference line labelled "open";
   - one y axis (reports an hour). Hours with no range show the line only,
     with a gap in the area, and the tooltip says why ("too little history
     for a range").
   - Persistence forecasts have no range and say so.
4. **How this was made.** `method_notes`, plus the model version and the
   issued time, in small secondary text.

Probability and reports are two charts on purpose. They are different
quantities on different scales, and one chart with two y axes would invite
reading one against the other.

## Confidence

Confidence answers "how far to trust this hour", separate from the
probability itself:

| Level | Strip | Words in the tooltip |
| --- | --- | --- |
| high | Solid line, secondary ink | "High confidence" and the first reason |
| medium | Dashed line, secondary ink | "Medium confidence" and the reason |
| low | No line | "Low confidence" and the reason, for example "No data for the last 14 hours" |

The detail panel lists every reason for the selected hour on hover, largest
effect first, as the API orders them. The range in the reports chart is the
other half of the uncertainty story: how wide the outcomes could be.

## Controls

One row above the charts, styled like the Statistics filters:

| Control | Values | Default | API parameter |
| --- | --- | --- | --- |
| Horizon | 6, 12, 24, 48 hours (segmented buttons) | 24 | `horizon_hours` |
| Bands | Toggle chips for each band heard recently | All on | `band` (repeated) |
| Mode | FT8, FT4, CW, All | FT8 | `mode` |
| Station | Callsign text box plus Sender/Receiver | Empty | `/forecasts/stations` |

- Controls change the URL hash (`#/forecasts?horizon=48&band=10m`), so views
  can be linked and Back works.
- The model is not a visitor control. It is the server default, named in
  "How this was made".
- An invalid callsign shows the API's validation message under the box; a
  station never heard shows its `unavailable` message in the panel.

## Table view

For screen readers, print and anyone who prefers numbers. Every card has a
"Show table" switch, as on the Statistics view. The overview's table lists
each band's best hours and what "open" means. Each detail table has one row
per hour: hour (UTC), chance, expected reports, range, confidence and why.
It uses the same data, with no hidden values.

## States

| State | Shown |
| --- | --- |
| Loading | Skeleton grid rows with the controls usable; previous data stays until new data arrives |
| Every target unavailable | The messages, and a line saying forecasts need about a month of history |
| Request failed | "Forecasts couldn't be loaded" with a Retry button; the error code in small text |
| Stale (older than the next rollup) | Subtitle shows "data through HH:00 UTC" in warning ink with an icon and the word "stale" |

## On the globe

Story 8.2 also adds a compact **Next hours** panel to the globe's
information region:
- **Contents:** for the band selected in the globe's filters, a one-row
  version of the overview grid for the next 12 hours, with the best-hours
  text and a link to the Forecasts view.
- **No band selected:** the panel lists the best-hours line for each band.
- **Not on the globe itself:** forecasts are not drawn on the globe.
  Rollups have no geography (see the Forecast Engine), so a forecast
  can't honestly be placed on a map.

## Accessibility

- Every cell, column and point is reachable by keyboard: arrow keys move
  through hours, and Up/Down through bands in the grid.
- Identity is never colour alone. Bands are labelled by name. Confidence
  uses line style, never colour, and the levels are written in tooltips
  and the table.
- Text uses the dashboard's text inks, never series colours.
- The sequential ramp and the band colours are validated against the dark
  chart surface (`#0b1826`) with the dataviz palette checker. The band
  colours are the statistics palette's, already validated.
- `prefers-reduced-motion`: no transitions between updates.

## Related

- [Forecast API](../../backend/docs/api/Forecast_API.md): every field shown
  here.
- [Forecast Engine](../../backend/docs/architecture/Forecast_Engine.md):
  what "open", the range and confidence mean.
- [Radio Weather Globe UI Reference](Wireframes.md): the globe's regions.
