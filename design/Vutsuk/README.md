# Tartarus design submission: Sakura Noir

**Figma (view-only):** _paste your public link here before opening the PR_

## What is here
| File | What it is |
|---|---|
| `app.html` | Clickable prototype of every screen: landing and upload, analysis in progress, results (findings, bit planes, hex view, downloads), history, wiki article, cheatsheet, 404, error and rate-limited. Responsive from 390px to 1440px. |
| `components.html` | Components page: buttons, tool-card states, badges, inputs, tabs, toasts, progress ring and skeleton. |
| `landing.html` | Earlier landing-page study. |
| `tokens.md` | Colour, type, spacing, radius and motion tokens. |
| `export.mjs` | Optional script that exports every screen as a PNG. |
| `exports/` | PNG exports of each screen at 1440px and 390px. |

## Direction
Ivory paper, ink-black text, one crimson accent. Petals and waves appear only where they add meaning.
- **Bubble-wrap bit planes:** each bit is a bubble. Raised is 1 and pressed flat is 0.
- **Ensō loader:** a brushstroke circle that completes as each tool finishes.
- **Hanko stamps:** result badges that press in. Each state also has its own icon and border style, so colour is never the only signal.
- **Sharp data:** hex, tables and inputs use a 2px radius. Only pills and bubbles are round.

## Run it
Open `app.html` in Chrome, Edge or Firefox (double-click it). Use the nav to move between screens, or go straight to a screen with `app.html#/results`, `#/history`, `#/wiki`, `#/cheatsheet`, `#/404`, `#/error` or `#/limited`. An internet connection is needed once to load the fonts.

## Implementation notes
- Tailwind: map the tokens in `tokens.md` to `theme.extend` (colours, fontFamily, borderRadius `data` 2px / `card` 8px). Dark mode uses `data-theme="dark"` on the root element.
- The prototype uses hash routes. In React Router, the same paths map to pages in `frontend/src/pages/`.
- Bubble grids and hex bytes are real `<button>` elements with `aria-pressed`, so they work with the keyboard.
- Respect `prefers-reduced-motion`: the prototype already turns off petals, bobbing bubbles and the stamp press.
- All sample data (file names, hashes, bytes, entropy) is illustrative, not analysis output.
