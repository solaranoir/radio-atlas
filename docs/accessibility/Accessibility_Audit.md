# Accessibility Audit

This is Phase 5 Story 1.1 (#189), the audit for Epic 1 (#188). The audit was carried out on 2026-12-24 against `main` at commit `4894c8d`.

**Standard:** WCAG 2.2, levels A and AA.

**Method:**
1. **Automated scans.** axe-core 4.14, run through `@axe-core/playwright`, checked every view and the main interactive states in Chromium at 1440 × 900. The scans used the tags `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa` and `wcag22aa`.
2. **Reflow and text-size measurements.** The same harness measured horizontal overflow at a width of 320 px, and with text at 200%.
3. **Manual review.** I reviewed the components, styles and keyboard handlers by hand, and computed contrast for every text and border colour in use.

Running it yourself:

```sh
cd frontend && npm run test:a11y      # writes test-results/a11y/<state>.json
```

Screen reader testing with VoiceOver or NVDA, keyboard-only sessions in a real browser, and the issues that remain are covered in [Accessibility_Conformance.md](Accessibility_Conformance.md) (Story 1.5, #193). Since then, `npm run test:a11y` has been a CI gate that fails on any violation.

## Summary

The app starts from a reasonable base. The things that work well already:
- Statistics and Forecasts each have a table view for every chart.
- The timeline slider is a native range input with a time value.
- The expanded timeline is a modal `<dialog>`.
- Popovers move focus into themselves and close with Escape.
- Focus rings are visible across the views.
- Most text has strong contrast.
- The globe respects reduced motion.

The automated scans found **2 distinct violations** across 10 states.

The biggest gaps are on the **globe**:
- Its content exists only as pictures on a canvas, so a screen reader user gets counts but not the reports themselves.
- It does have keyboard controls, but nothing tells anyone they exist.

## Automated results

| State | Violations |
| --- | --- |
| Globe, live | `aria-prohibited-attr` ×1 |
| Globe, after a replay seek | `aria-prohibited-attr` ×1 |
| Timeline, expanded | `aria-prohibited-attr` ×1 |
| Anomaly popover | none |
| Story panel | none |
| Story flag form | none |
| Statistics | none |
| Statistics, table shown | `scrollable-region-focusable` ×1 |
| Forecasts | none |
| Forecasts, table shown | none |

axe couldn't decide **colour contrast** for 37 elements on translucent panels over the globe canvas, so I checked those by hand (see Contrast below). It flagged **`aria-label` on elements with no role** in four places, which is A11Y-04 below.

| Measurement | Globe | Statistics | Forecasts |
| --- | --- | --- | --- |
| Horizontal overflow at 320 px (1.4.10) | **102 px** | 0 | 0 |
| Horizontal overflow with text at 200% (1.4.4) | 0 | 0 | 0 |

## Findings

**Priorities:**
- **P1** blocks a group of users from a core task.
- **P2** is a WCAG AA failure with a workaround.
- **P3** is a minor failure or a best practice.

**Owner** is the story that fixes it: 1.2 is keyboard (#190), 1.3 is screen reader (#191), 1.4 is visual (#192).

| ID | Finding | WCAG | Priority | Owner |
| --- | --- | --- | --- | --- |
| A11Y-01 | **The globe's reports have no text alternative.** Arcs and points are drawn on a canvas. The `role="application"` element only has a name, and the side panels give counts and the selected path. A screen reader user can't find out which reports are on the globe. Provide a "Show reports as a table" view of the reports currently drawn, as the Statistics charts already do. | 1.1.1, 1.3.1 | P1 | 1.3 |
| A11Y-02 | **The globe's keyboard controls can't be discovered.** The arrow keys rotate, `+` and `-` zoom, Enter selects "at the centre" and Escape clears. None of this is shown on screen or linked with `aria-describedby`. Enter also selects whatever is at the centre with no visible marker, so a keyboard user can't tell what they'll pick. Add visible key hints, a centre marker while focused, and a description on the globe. | 2.1.1, 3.3.2, 2.4.7 | P1 | 1.2 |
| A11Y-03 | **The Statistics table's scroll area can't be reached by keyboard** (`.chart-table`). A wide table scrolls sideways, but the container can't take focus, so keyboard users can't scroll it. Make the region focusable (`tabIndex=0`), with a label. | 2.1.1 | P1 | 1.2 |
| A11Y-04 | **`aria-label` on `div`s with no role is ignored**, on `.timeline__anomaly-lane` (an axe violation), `.timeline__axis`, "Replay controls" and `.layer-controls`. Screen readers drop these names. Use `role="group"`, or a `section` with a heading. | 4.1.2, 1.3.1 | P2 | 1.3 |
| A11Y-05 | **The page title is "frontend" on every view.** Use "Globe · Radio Atlas", "Statistics · Radio Atlas" and so on, updated on each route change. | 2.4.2 | P2 | 1.3 |
| A11Y-06 | **Form field borders are too faint.** Text inputs and selects have borders of 1.5–1.8:1 against the surface; inputs need 3:1. This affects the callsign search, the band and mode selects and the statistics filters. Buttons are labelled by their text, so their borders aren't required. | 1.4.11 | P2 | 1.4 |
| A11Y-07 | **The Globe view overflows at 320 px.** The header's navigation (`nav.app-nav`) doesn't wrap, causing 102 px of horizontal scrolling. Statistics and Forecasts already wrap. | 1.4.10 | P2 | 1.4 |
| A11Y-08 | **Replay announces itself every second.** The status line "Playing <time> UTC" is a polite live region whose text changes with every stream frame, so screen readers keep reading it. Announce changes of state (playing, paused, end of history, seek done) rather than every position. There's also no announcement when a forecast finishes loading. | 4.1.3 | P2 | 1.3 |
| A11Y-09 | **There's no skip link.** Every view starts with the header and navigation, and the Globe view also has filter and layer controls before the globe itself. Landmarks exist (`main`, `nav`, `header`), so 2.4.1 is met, but a "Skip to content" link would help keyboard users. | 2.4.1 (best practice) | P3 | 1.2 |
| A11Y-10 | **Placeholder text is below 4.5:1.** `#6f879d` is used for the statistics callsign placeholder and the panel placeholder text. It measures 4.38:1 on control backgrounds and 3.92:1 on selected ones. | 1.4.3 | P3 | 1.4 |
| A11Y-11 | **The story panel's focus return is unverified.** It's a non-modal dialog: focus moves in, and Escape or Close dismisses it. It still needs checking that focus goes back to "Explain this" on close. The anomaly popover does restore focus. | 2.4.3 | P3 | 1.2 |
| A11Y-12 | **Withdrawn (2026-12-24, Story 1.4): not an issue.** The audit said the globe showed band by colour alone. In fact every signal arc is drawn in one colour (`#66ccff`, `createSignalArc.ts`), so colour carries no band information there. Elsewhere, colour is never the only cue either: the heatmap has tables and tooltips, anomaly severity uses a shape and a word, and band keys come with names. | 1.4.1 | n/a | 1.4 |
| A11Y-13 | **Chart tick labels are fixed in `px`** (11 and 12 px in the SVG charts), so they ignore the browser's default text-size setting. Page zoom still scales them, so 1.4.4 is met. Moving them to `rem` would respect the setting. | 1.4.4 (best practice) | P3 | 1.4 |

## Contrast

All ratios are against the chart surface `#0b1826`, a control (`#102132`), a selected control (`#152a40`), and the worst case for the globe's panels: `rgba(8, 20, 33, 0.94)` over a white canvas pixel.

| Colour | Used for | Lowest ratio |
| --- | --- | --- |
| `#e7edf6`, `#dce8f3`, `#d7e3ee`, `#c6d5e4` | Primary text | 9.8:1 |
| `#b4c6d8`, `#9fb7ce` | Secondary text | 7.1:1 |
| `#8faac2` | Secondary ink (labels, axes) | 6.1:1 |
| `#6f879d` | Placeholders | **3.9:1** (A11Y-10) |
| `#e7dba8`, `#a5b4fc` | Accents, anomaly default | 7.3:1 |
| `#79c7ff` | Focus outline | 9.7:1 |
| Control borders, `rgba(148,184,216,0.14–0.24)` | Inputs, selects, buttons | **1.3–1.8:1** (A11Y-06) |

## Already in place

| Area | What's there |
| --- | --- |
| Structure | `lang="en"`; `main`, `nav` and `header` landmarks; a heading on each view. |
| Charts | Statistics and Forecasts charts have accessible names and a table view. The forecast grid is an ARIA grid with arrow-key navigation, and announces the hour under the cursor. |
| Timeline | A native range input with `aria-valuetext`. The expanded view is a modal `<dialog>` that closes with Escape. Anomaly markers are buttons with full descriptions. |
| Popovers | The anomaly popover and story panel take focus, close with Escape and have labels. The flag form's fields have labels, and focus moves to its confirmation. |
| Focus | 25 `:focus-visible` rules. The two `outline: none` rules (the globe, and chart bars) each have a visible replacement. |
| Motion | The globe and anomaly layers follow `prefers-reduced-motion`, and so do the Statistics and Forecasts transitions. |
| Text at 200% | No view overflows. |

## Order of work

1. **Story 1.2, keyboard:** A11Y-02, A11Y-03, A11Y-09 and A11Y-11, plus focus order across views.
2. **Story 1.3, screen reader:** A11Y-01, A11Y-04, A11Y-05 and A11Y-08.
3. **Story 1.4, visual:** A11Y-06, A11Y-07, A11Y-10, A11Y-12 and A11Y-13, and confirm reduced motion everywhere.
4. **Story 1.5, testing:** turn the scan into a gate that fails on any violation, then do manual keyboard-only and screen reader sessions and record what remains.

## Progress

| Story | Fixed | Notes |
| --- | --- | --- |
| 1.2 Keyboard (#190) | A11Y-02, A11Y-03, A11Y-09, A11Y-11 | **Globe:**<ul><li>visible key hints, linked to the globe with `aria-describedby`;</li><li>a centre marker shown while the globe has keyboard focus.</li></ul>**Statistics tables:** focusable, labelled scroll regions.<br>**Skip link:** "Skip to content" is the first Tab stop on every view. It moves focus without changing the hash route.<br>**Story panel:** checked that focus returns to the anomaly button.<br>**Also found and fixed:** Play/Pause lost keyboard focus after being pressed. It was briefly disabled while its request ran; it's now `aria-disabled` instead. `tests/e2e/keyboard.e2e.spec.ts` covers all of this. |
| 1.3 Screen reader (#191) | A11Y-01, A11Y-04, A11Y-05, A11Y-08 | **Globe:** "Show reports as a table" lists the same filtered reports the globe draws, newest first, in a labelled table.<br>**Labels:** `role="group"` added where `aria-label`s were being ignored.<br>**Page titles:** each view has its own, such as "Globe · Radio Atlas", updated on every route change.<br>**Replay:** a hidden live region announces changes of state ("Ready to play from …", "Playing at 1 hour per second.", "Replay reached the end of history.") instead of the visible line, which changes every frame.<br>**Forecasts:** already announced their update through the subtitle's live region; this was checked.<br>**Charts:** already had accessible names and table views.<br>`npm run test:a11y` now reports **no violations**, and `tests/e2e/screenReader.e2e.spec.ts` covers the changes. |
| 1.4 Visual (#192) | A11Y-06, A11Y-07, A11Y-10, A11Y-13; A11Y-12 withdrawn | **Field borders:** `#5f7b96`, which is 3.3–4.3:1 against every background the fields sit on.<br>**Globe at 320 px:** no longer overflows. The header wraps, and a malformed nested CSS block that kept phones at `100vh` is fixed.<br>**Placeholders:** `#8faac2`, 6.8:1.<br>**Chart tick labels:** now in `rem`.<br>**Reduced motion is app-wide:** the Animation setting (System, Reduce motion, Full) is loaded at start-up and resolved against the system preference. It sets `<html data-motion>`, which stops transitions and animations in every view; before, the setting only affected the globe.<br>**Measurements:** no overflow at 320 px or with text at 200% in any view, and `npm run test:a11y` reports no violations. `tests/e2e/visualAccessibility.e2e.spec.ts` covers all of this. |
| 1.5 Testing (#193) | (gate and checklists) | **CI gate:** `npm run test:a11y` now **fails** on any WCAG violation, on overflow at 320 px or 200% text, on any keyboard-reach or focus-indicator failure, and on any heading or landmark failure. It runs in CI after the end-to-end tests.<br>**Found and fixed while writing the tests:**<ul><li>a date field's calendar button had no focus ring and a dark icon;</li><li>the Globe view had no `h1`;</li><li>two forecast chart headings skipped a level.</li></ul>**Still to do:** the manual keyboard and screen reader checklists and the known issues are in [Accessibility_Conformance.md](Accessibility_Conformance.md). **The manual sessions are still to be run by a person.** |
