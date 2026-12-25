# Accessibility Conformance

This is Phase 5 Story 1.5 (#193), the testing story for Epic 1 (#188). It covers:
- what is tested automatically on every change;
- how to test by hand with a keyboard and a screen reader;
- the issues that remain.

The findings and their fixes are in [Accessibility_Audit.md](Accessibility_Audit.md).

**Standard:** WCAG 2.2, levels A and AA.
**Status (2026-12-24):** every automated check passes. The manual keyboard and screen reader sessions below **have not been run by a person yet** (see [Known issues](#known-issues)).

## Automated tests

```sh
cd frontend && npm run test:a11y
```

This runs in CI as **Accessibility conformance tests**, in the Frontend CI workflow's end-to-end job. It **fails the build** on any of the following:

| Spec | Checks | WCAG |
| --- | --- | --- |
| `tests/a11y/wcag.spec.ts` | axe-core scans of 10 states, with the tags `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa` and `wcag22aa`:<ul><li>Globe, live and after a replay seek</li><li>expanded timeline</li><li>anomaly popover, story panel and flag form</li><li>Statistics, chart and table</li><li>Forecasts, chart and table</li></ul>Any violation fails. | Everything axe can decide |
| `tests/a11y/wcag.spec.ts` | No horizontal scrolling at 320 px, or with text at 200%, in any view. | 1.4.10, 1.4.4 |
| `tests/a11y/keyboard.spec.ts` | Tabs through every view from the top until focus comes back round, and checks:<ul><li>the skip link is first;</li><li>every stop shows a focus indicator;</li><li>every visible control is reached;</li><li>focus never gets stuck.</li></ul> | 2.1.1, 2.1.2, 2.4.1, 2.4.7 |
| `tests/a11y/structure.spec.ts` | One `main` and one "Views" navigation per view, exactly one `h1`, headings that never skip a level, and the named regions and groups screen readers jump between. | 1.3.1, 2.4.6 |
| `tests/e2e/keyboard.e2e.spec.ts`<br>`tests/e2e/screenReader.e2e.spec.ts`<br>`tests/e2e/visualAccessibility.e2e.spec.ts` | Behaviour from Stories 1.2–1.4:<ul><li>keyboard control of the globe and the story panel's focus return;</li><li>page titles, the globe reports table, and replay announcing changes of state only;</li><li>reduced motion app-wide, field borders, reflow.</li></ul> | 2.1.1, 2.4.2, 2.4.3, 4.1.3, 1.4.11, 2.3.3 |

The run writes these files to `frontend/test-results/a11y/` (CI uploads that folder when a run fails):

| File | What it holds |
| --- | --- |
| `<state>.json` | Violations, plus the checks axe couldn't decide ("incomplete") |
| `focus-<view>.json` | The tab order |
| `tree-<view>.yml` | The accessibility tree, which is what a screen reader reads from |

I checked that the gate really fails: removing one fix from Story 1.3 (`role="group"` on the anomaly lane) made `wcag.spec.ts` fail with `aria-prohibited-attr`.

**What automation can't do:**
- **Contrast on the globe's translucent panels.** axe can't decide it, so it was checked by hand ([audit, Contrast](Accessibility_Audit.md#contrast)).
- **Whether announcements make sense when heard.** That needs a real screen reader.
- **Browsers other than Chromium.**

## Manual keyboard-only test

Use a desktop browser with the mouse put away, on a production build (`npm run build && npm run preview`) or the deployed site. Check that a focus ring is visible at every step.

| # | Steps | Expected |
| --- | --- | --- |
| K1 | Load the Globe view and press Tab once. | "Skip to content" appears. Pressing Enter moves focus to the globe. |
| K2 | With the globe focused, use the arrow keys, `+`, `-`, Enter and Escape. | It rotates and zooms. A reticle marks the centre. Enter selects what's under the reticle, and Escape clears the selection. The key hint is visible under the globe. |
| K3 | Tab to "Show reports as a table", press Enter, then Tab into the table. | The table opens and its region takes focus. The arrow keys scroll it. |
| K4 | Tab to the timeline. Use the arrow keys on the slider, then choose Play, change the speed, and choose Pause and "Return to live". | Each control works from the keyboard. Play stays focused while a seek runs. |
| K5 | Open an anomaly marker, then "Explain this", then close with Escape. | Focus moves into the popover, then the story panel, and goes back to "Explain this" on close. |
| K6 | Open the expanded timeline, then press Escape. | The dialog closes and focus goes back to the button that opened it. |
| K7 | Statistics: change every filter and look up a station. Switch a chart to its table, and scroll a wide table with the arrow keys. | Everything is reachable and works. No focus is lost when the charts reload. |
| K8 | Forecasts: change the horizon and the bands. Move through the grid with the arrow keys, Home and End, then press Enter on a cell. | The grid moves one cell at a time and announces the hour. Enter opens that band's detail. |
| K9 | Repeat K1 and K7 at 320 px wide (or 400% zoom). | Nothing needs sideways scrolling, and nothing is hidden behind anything else. |

## Manual screen reader test

Use VoiceOver with Safari on macOS (Cmd+F5), and NVDA with Firefox or Chrome on Windows. Run each step with both if you can.

| # | Steps | Expected |
| --- | --- | --- |
| S1 | Load each view, then open the rotor or elements list (VO+U on macOS, Insert+F7 on Windows). | **Page title:** "Globe · Radio Atlas", "Statistics · Radio Atlas" or "Forecasts · Radio Atlas".<br>**Headings:** one `h1` per view.<br>**Landmarks:** main and navigation; on the Globe view, also "Globe controls" and "Information panel". |
| S2 | Move to the globe. | It's announced as "Interactive radio weather globe", application, followed by the key hint. |
| S3 | Open "Show reports as a table" and read a few rows. | The table is named with its count. Each cell is announced with its column header: Time, Band, Heard from, Heard by, SNR. |
| S4 | Seek the timeline, press Play, wait 30 seconds, then press Pause. | **On seek:** you hear "Ready to play from <time> UTC."<br>**On Play:** you hear "Playing at <speed>." once, with nothing more while it plays.<br>**On Pause:** you hear "Ready to play from …" again. |
| S5 | Statistics: change a filter. | The charts update without a stream of announcements. Each chart's name, and its table, can be read. |
| S6 | Forecasts: change the horizon. | The subtitle announces the new forecast window once. Grid cells read as band, hour and chance. |
| S7 | Open an anomaly and its story, then flag the story. | The popover and panel are announced by name. The flag form's fields have labels, and the confirmation is read. |

**Recording results:** add a row for each run, with the date, browser and screen reader, the steps that passed, and any new finding (A11Y-14 onwards) with its WCAG criterion.

| Date | Tester | Setup | Result |
| --- | --- | --- | --- |
| | | | |

## Known issues

| # | Issue | Impact | Plan |
| --- | --- | --- | --- |
| KI-1 | **The manual keyboard and screen reader sessions above haven't been run by a person.** Automated tests cover keyboard reach, focus visibility and traps, and the accessibility tree, but not how the app sounds in VoiceOver or NVDA. | **Unknown.** Some issues can only be found by listening. | Run K1–K9 and S1–S7, then record the results above. |
| KI-2 | **Individual arcs on the globe can't be reached one by one.** The keyboard selects whatever is under the reticle. The reports table gives the same information as text. | Low. The text alternative is complete. | None planned. |
| KI-3 | **Automated tests run only in Chromium.** Native controls vary by browser: for example, Chromium gives the date field a separate calendar button stop, and Safari and Firefox don't. | Low. | The manual tests cover Safari and Firefox. |
| KI-4 | **No banner landmark.** Each view's header sits inside `main`. `nav` and `main` are present, so WCAG 1.3.1 and 2.4.1 are met. | Very low. It's a best practice. | Move the header out of `main` the next time the layouts change; all three CSS grids depend on where it sits now. |
| KI-5 | **Forced colours (Windows High Contrast) isn't tested.** The charts and the globe use custom colours. | Unknown. | Check the next time someone has a Windows machine to hand. |
| KI-6 | **Contrast on translucent panels over the globe is checked by hand.** axe can't decide it, so a colour change there wouldn't fail CI. | Low. | Keep to the [contrast table](Accessibility_Audit.md#contrast) colours. |
