# Tartarus design tokens (Sakura Noir) — draft v0.1

Contrast ratios are hand-calculated; re-check final values at https://webaim.org/resources/contrastchecker/ before merging.

## Colour
| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | #F7F3EB | #171416 | Page background |
| `--surface` | #FFFCF7 | #282126 | Cards, inputs, panels |
| `--ink` | #211C1C | #F2EAE5 | Primary text |
| `--muted` | #5E5456 (6.6:1) | #B8A9AB (8.1:1) | Secondary text |
| `--accent` | #A6283A (6.4:1 on bg) | #E0707F (5.9:1 on bg) | Buttons, links, stamps, focus |
| `--on-accent` | #FFFCF7 | #171416 | Text on accent fills |
| `--sakura` | #E8A7B2 | #D69AA8 | Bubbles, petals (decorative only, never text) |
| `--rose` | #D8B5B5 | #6B4A55 | Borders on soft elements |
| `--line` | #D8CFC4 | #463A40 | Dividers, table rules |

Status stamps share the accent colour and differ by icon and wording (Found, Nothing, Error, Timeout), so colour is never the only signal.

## Type
| Role | Family | Fallback |
|---|---|---|
| Display and headings | Shippori Mincho 500/700 | Hiragino Mincho ProN, Yu Mincho, serif |
| Interface | Inter 400/500/600 | system-ui, sans-serif |
| Hashes, hex, bytes | JetBrains Mono 400 | ui-monospace, monospace |

Scale (px / line-height): 68/1.12 display, 40/1.2 h1, 28/1.25 h2, 20/1.3 h3, 18/1.6 lead, 16/1.6 body, 14/1.5 small, 13/1.4 data.
Body line length: 52 to 70 characters.

## Spacing (8-point)
4, 8, 16, 24, 32, 48, 64, 96

## Radius (three values only)
- `2px` data: tables, hex view, inputs
- `8px` cards, panels, buttons
- `999px` / `50%` pills and bubbles

## Motion
Hover 150ms, state changes 200 to 300ms, stamp press 500ms. Petals, floating bubbles and stamp press are disabled under `prefers-reduced-motion`.
