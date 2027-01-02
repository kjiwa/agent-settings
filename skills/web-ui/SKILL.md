---
name: web-ui
description: Use when creating or editing HTML, CSS, front-end components, or any page a person views in a browser or terminal pane, and before verifying rendered output. Covers shared components, theming, accessibility, states, copy, layout, and the Playwright verification routine.
---

# Web UI

Applies to every web surface. When `/frontend-design` is also loaded, it governs the
look; the rules here still apply.

## Components
- One shared component per control (button, segmented control, stat row, dark palette).
  Reuse the existing one; do not copy it.
- Match the existing surfaces before inventing a pattern, unless the task is a redesign.

## Tokens and theme
- Spacing, type, color, radius, and breakpoint values come from tokens. No literals in
  component CSS.
- Honour the theme the user chose, not only the OS setting: set `color-scheme` from it.
- `theme-color` follows the scheme and equals the header background.
- A surface with one theme sets `color-scheme` to that theme explicitly.

## Accessibility
- Visible `:focus-visible` ring on every interactive element.
- Native `<dialog>` for modals. Errors use `aria-invalid` and `aria-describedby`.
- On a view change, move focus to the new view's `h1`. When a change removes the focused
  element, move focus to the nearest surviving heading, never `body`.
- An `aria-live` region announces a result, not every keystroke.
- A region that scrolls is focusable (`tabindex="0"`).
- Contrast measured, not eyeballed: 4.5:1 for text, 3:1 for rules and borders, in both
  themes.
- Touch targets at least 44px.

## States
- Every surface that loads data has loading, empty, and error states.
- An error offers a retry and keeps what the user typed.
- An unknown route says so.
- Loading skeletons mirror the final layout so nothing shifts when data arrives.

## Copy
- Every number has a caption that names what it measures and its exact scope.
- No internal ids, jargon, or raw reprs on screen.
- No `--` as a dash. Quote user-supplied values.

## Layout
- Mobile is a first-class target.
- No fixed-width grid tracks, fixed-width inputs, or `nowrap` spans that can overflow.
  Use `minmax(0, 1fr)` and wrap within the field.
- Nothing overflows its own container (a card, a table wrapper, a code block) unless that
  container is a scroll region.
- If the page has config toggles, the layout is the same with each on or off.
- Fewer equal-weight buttons: demote secondary actions to a menu, and open a section by
  default only when it needs attention.
- An image or diagram in a README has an opaque background: GitHub renders it on a dark
  canvas.

## Verify
Static checks do not count. Render it.
1. Serve the page with the project's dev server when it has one, otherwise from a throwaway
   harness in the scratchpad. Use a fixture payload with long names, large numbers, and long
   error text.
2. Run `node <this skill's directory>/scripts/verify.mjs <url>`. It renders widths 320, 393,
   768, and 1280 in light and dark, the first three as a touch device and 1280 with a mouse,
   and fails on:
   - an element wider than its box that neither scrolls nor truncates with an ellipsis,
   - a page laid out wider than the viewport, as when the viewport meta tag is missing,
   - an interactive element under 44px on touch,
   - a WCAG A or AA violation that axe detects.
3. `--init <file.js>` runs a script before the page loads, for a theme or config toggle kept
   in storage. Run once per toggle state. `--wait-for <selector>` holds the checks until a
   page that fetches its data has rendered it. `--help` lists the other options.
4. If Chromium dies with a mach-port denial, the sandbox caused it; rerun that command outside
   the sandbox. If the script reports a missing Playwright, run the command it prints.
5. Judge every screenshot it writes yourself for clipping, misalignment, and contrast.
6. axe cannot measure a border or a rule. `scripts/contrast.mjs <hex> <hex>` prints the ratio
   of two hex colors.
7. A page behind a login or a seeded state needs its own harness. Import the assertions from
   `scripts/checks.mjs`; do not rewrite them. Run `smallTargets` in a context with `hasTouch`
   and `isMobile`.
8. For CLI output, repeat at `COLUMNS=40`, `80`, and `140`.
9. A layout defect is a class: write the width or overflow assertion, watch it fail,
   then fix every instance.
