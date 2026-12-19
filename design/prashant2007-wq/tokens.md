# TARTARUS Design System Tokens — "Washi & Sumi"

**Author:** Prashant S. Bisht (`prashant2007-wq`)  
**Issue:** `#6` — Complete Tartarus Interface Design System  
**Direction:** OpenCode ’26 (*Washi* paper, *Sumi* ink, *Hanko* crimson seal, cherry-blossom & *Seigaiha* wave details, plus *Sumi-e Night* dark mode)

---

## 1. Design Philosophy & Rationale

Tartarus is a CTF image steganalysis workbench inspired by Aperi’Solve. Rather than a generic dark-gray SaaS dashboard, the **Washi & Sumi** system treats each analysis like a forensic dossier printed on tactile *washi* paper:

1. **Crisp Woodblock Hierarchy (Zero Blurry Shadows):** Cards, buttons, and panels use `1.5px`–`2px` ink rules and hard `3px 3px 0px` woodblock offset shadows. This keeps dense hex dumps, bit-plane grids, and tool outputs razor-sharp.
2. **Hanko Stamp Status Badges:** Statuses (`FOUND`, `CLEAN`, `RUNNING`, `ERROR`, `TIMEOUT`, `24H TTL`) are styled as physical red/ink *hanko* seals (`-1.5deg` tilt, double inner rule) so flag discoveries pop immediately without screaming neon.
3. **Sliding Paper-Panel Tabs:** Results views (`Tool Cards`, `Bit-Plane Grid`, `Hex View`, `Downloads`) use layered *shoji* paper tabs that physically lift and merge with the active paper panel.
4. **Ensō Brush-Circle Loader:** Analysis progress is anchored by a hand-brushed *ensō* SVG ring that sweeps around the active tool counter.
5. **Sumi-e Night Mode:** Full dark-mode parity using warm charcoal ink (`#121110`) and moonlight *washi* text (`#F3EDE2`) to prevent eye strain during late-night CTFs.

---

## 2. Colour Tokens

### 2.1 Light Mode — "Washi Paper" (Default)

| Token | Value | Usage |
| --- | --- | --- |
| `--bg-paper` | `#F7F3EB` | Primary page canvas (warm *washi* paper) |
| `--bg-surface` | `#EFE9DC` | Secondary cards, sidebars, table headers |
| `--bg-elevated` | `#FBF9F4` | Active paper panels, modals, dropdowns |
| `--bg-inset` | `#E6DEC9` | Recessed hex view, code blocks, dropzone well |
| `--ink-primary` | `#181615` | Primary headings, body text, strong borders |
| `--ink-secondary` | `#4A443F` | Secondary labels, descriptions, metadata |
| `--ink-muted` | `#665E56` | Captions, timestamps, placeholder text |
| `--crimson-accent` | `#B81D24` | Primary CTA, active tab rule, *hanko* `FOUND` seal |
| `--crimson-hover` | `#96151B` | Primary CTA hover/pressed state |
| `--crimson-soft` | `#F4DFE0` | Highlighted flag rows, crimson tint wash |
| `--sakura-blossom` | `#D98A9C` | Decorative cherry-blossom petal accents |
| `--wave-indigo` | `#264653` | *Seigaiha* wave motif, `RUNNING` state, info links |
| `--pine-clean` | `#245C43` | `CLEAN` / `NOTHING` tool status |
| `--sienna-error` | `#9C3D12` | `ERROR` tool status, validation errors |
| `--ochre-timeout` | `#7D540B` | `TIMEOUT` / `RATE-LIMITED` warning state |
| `--border-ink` | `#2A2623` | Structural woodblock card & button borders |
| `--border-subtle` | `#D6CEC0` | Inner hairlines, table dividers, paper creases |

### 2.2 Dark Mode — "Sumi-e Night"

| Token | Value | Usage |
| --- | --- | --- |
| `--bg-paper` | `#121110` | Primary night canvas (*sumi* charcoal) |
| `--bg-surface` | `#1B1917` | Secondary cards, sidebars, table headers |
| `--bg-elevated` | `#24211E` | Active paper panels, modals, dropdowns |
| `--bg-inset` | `#0D0C0B` | Recessed hex view, code blocks, dropzone well |
| `--ink-primary` | `#F3EDE2` | Primary headings, body text (moonlight *washi*) |
| `--ink-secondary` | `#C5BDB0` | Secondary labels, descriptions, metadata |
| `--ink-muted` | `#9A9185` | Captions, timestamps, placeholder text |
| `--crimson-accent` | `#E5484D` | Luminous vermilion accent & `FOUND` seal |
| `--crimson-hover` | `#F06469` | Primary CTA hover/pressed state |
| `--crimson-soft` | `#3A181A` | Highlighted flag rows, crimson tint wash |
| `--sakura-blossom` | `#E598AA` | Decorative cherry-blossom petal accents |
| `--wave-indigo` | `#6BA3BA` | *Seigaiha* wave motif, `RUNNING` state, info links |
| `--pine-clean` | `#52B788` | `CLEAN` / `NOTHING` tool status |
| `--sienna-error` | `#F0805D` | `ERROR` tool status, validation errors |
| `--ochre-timeout` | `#E9C46A` | `TIMEOUT` / `RATE-LIMITED` warning state |
| `--border-ink` | `#3D3833` | Structural card & button borders |
| `--border-subtle` | `#2A2623` | Inner hairlines, table dividers |

### 2.3 WCAG 2.1 Contrast Verification

All foreground/background pairs were verified using relative luminance calculations (minimum `4.5:1` for normal text AA, `7.0:1` for AAA):

| Mode | Foreground | Background | Ratio | Compliance |
| --- | --- | --- | --- | --- |
| Light | `--ink-primary` (`#181615`) | `--bg-paper` (`#F7F3EB`) | **16.30:1** | WCAG AAA |
| Light | `--ink-secondary` (`#4A443F`) | `--bg-paper` (`#F7F3EB`) | **8.67:1** | WCAG AAA |
| Light | `--ink-muted` (`#665E56`) | `--bg-paper` (`#F7F3EB`) | **5.75:1** | WCAG AA |
| Light | `--ink-primary` (`#181615`) | `--bg-surface` (`#EFE9DC`) | **14.91:1** | WCAG AAA |
| Light | `--crimson-accent` (`#B81D24`) | `--bg-paper` (`#F7F3EB`) | **5.86:1** | WCAG AA |
| Light | `--bg-elevated` (`#FBF9F4`) | `--crimson-accent` (`#B81D24`) | **6.16:1** | WCAG AA |
| Light | `--wave-indigo` (`#264653`) | `--bg-paper` (`#F7F3EB`) | **9.11:1** | WCAG AAA |
| Light | `--pine-clean` (`#245C43`) | `--bg-paper` (`#F7F3EB`) | **7.06:1** | WCAG AAA |
| Light | `--sienna-error` (`#9C3D12`) | `--bg-paper` (`#F7F3EB`) | **6.14:1** | WCAG AA |
| Light | `--ochre-timeout` (`#7D540B`) | `--bg-paper` (`#F7F3EB`) | **6.03:1** | WCAG AA |
| Dark | `--ink-primary` (`#F3EDE2`) | `--bg-paper` (`#121110`) | **16.19:1** | WCAG AAA |
| Dark | `--ink-secondary` (`#C5BDB0`) | `--bg-paper` (`#121110`) | **10.13:1** | WCAG AAA |
| Dark | `--ink-muted` (`#9A9185`) | `--bg-paper` (`#121110`) | **6.07:1** | WCAG AA |
| Dark | `--ink-primary` (`#F3EDE2`) | `--bg-surface` (`#1B1917`) | **15.04:1** | WCAG AAA |
| Dark | `--crimson-accent` (`#E5484D`) | `--bg-paper` (`#121110`) | **4.82:1** | WCAG AA |
| Dark | `--wave-indigo` (`#6BA3BA`) | `--bg-paper` (`#121110`) | **6.80:1** | WCAG AA |
| Dark | `--pine-clean` (`#52B788`) | `--bg-paper` (`#121110`) | **7.62:1** | WCAG AAA |
| Dark | `--sienna-error` (`#F0805D`) | `--bg-paper` (`#121110`) | **7.14:1** | WCAG AAA |
| Dark | `--ochre-timeout` (`#E9C46A`) | `--bg-paper` (`#121110`) | **11.29:1** | WCAG AAA |

---

## 3. Typography Scale

### 3.1 Font Families

| Role | Stack |
| --- | --- |
| `--font-display` | `'Shippori Mincho', 'Hiragino Mincho ProN', 'Noto Serif JP', Georgia, serif` |
| `--font-sans` | `'Inter', -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif` |
| `--font-mono` | `'JetBrains Mono', 'SF Mono', 'Menlo', monospace` |

### 3.2 Type Scale (Major Third `1.25` + Forensic Micro-Sizes)

| Token | Size | Line Height | Weight | Tracking | Usage |
| --- | --- | --- | --- | --- | --- |
| `--text-hero` | `48px` / `3rem` (`34px` mobile) | `1.1` | `700` | `-0.02em` | Landing hero, 404/429 display |
| `--text-h1` | `32px` / `2rem` (`26px` mobile) | `1.2` | `700` | `-0.015em` | Page titles, Wiki article title |
| `--text-h2` | `24px` / `1.5rem` | `1.25` | `700` | `-0.01em` | Section headers, Results summary |
| `--text-h3` | `18px` / `1.125rem` | `1.35` | `600` | `0` | Tool card titles, modal headers |
| `--text-body` | `15px` / `0.9375rem` | `1.6` | `400` | `0` | Prose, Wiki body, descriptions |
| `--text-sm` | `13px` / `0.8125rem` | `1.5` | `500` | `0.01em` | Secondary UI, table cells, tabs |
| `--text-mono` | `13px` / `0.8125rem` | `1.55` | `400` | `0` | Hex view, CLI commands, hashes |
| `--text-stamp` | `11px` / `0.6875rem` | `1.0` | `700` | `0.12em` | Hanko stamp badges (uppercase) |

---

## 4. Spacing Scale (4px Base Grid)

| Token | Value | Common Usage |
| --- | --- | --- |
| `--space-1` | `4px` | Icon-to-label gap, stamp padding |
| `--space-2` | `8px` | Tight inline gaps, badge spacing |
| `--space-3` | `12px` | Input padding, compact card gaps |
| `--space-4` | `16px` | Standard card padding (mobile), grid gutter |
| `--space-5` | `20px` | Component internal spacing |
| `--space-6` | `24px` | Standard card padding (desktop), section gap |
| `--space-8` | `32px` | Major layout gutters |
| `--space-12` | `48px` | Vertical section rhythm |
| `--space-16` | `64px` | Hero vertical breathing room |

**Layout Containers:**
- Desktop (`1440px` frame): `max-width: 1200px`, horizontal padding `40px`, 12-column grid (`24px` gutter).
- Mobile (`390px` frame): `100%` fluid width, horizontal padding `16px`, 4-column grid (`12px` gutter).

---

## 5. Border Radius, Borders & Elevation

| Token | Value | Usage |
| --- | --- | --- |
| `--radius-none` | `0px` | Hex view cells, bit-plane tiles, stamp outer rules |
| `--radius-xs` | `2px` | Stamp badges, inline code tags |
| `--radius-sm` | `4px` | Buttons, inputs, sliding paper tabs (top corners) |
| `--radius-md` | `6px` | Tool cards, callouts, toasts |
| `--radius-lg` | `8px` | Hero dropzone, modal panels |
| `--radius-full` | `9999px` | Brush-circle loader, pill toggles |

| Elevation Token | Value | Usage |
| --- | --- | --- |
| `--shadow-woodblock-sm` | `2px 2px 0px var(--border-ink)` | Small buttons, active chips |
| `--shadow-woodblock-md` | `4px 4px 0px var(--border-ink)` | Tool cards, dropzone, toast notifications |
| `--shadow-woodblock-lg` | `6px 6px 0px var(--border-ink)` | Modals, featured results dossier |

---

## 6. Motion & Interaction Tokens

| Token | Value | Usage |
| --- | --- | --- |
| `--ease-paper` | `cubic-bezier(0.22, 1, 0.36, 1)` | Sliding paper-panel tabs, drawer reveal |
| `--duration-fast` | `140ms` | Button press (`translate(2px, 2px)`), hover states |
| `--duration-panel` | `260ms` | Tab panel slide & ink-border transition |
| `--duration-enso` | `1800ms` | Continuous *ensō* brush-circle rotation |

---

## 7. Exported Assets Index

All exports live in `design/prashant2007-wq/`:

| File | Viewport | Screen / Subject |
| --- | --- | --- |
| `01-landing-upload-desktop.png` | `1440px` | Landing & Image Upload (with optional password + 24h TTL notice) |
| `01-landing-upload-mobile.png` | `390px` | Landing & Image Upload (Mobile) |
| `02-analysis-progress-desktop.png` | `1440px` | Analysis in Progress (Ensō brush-circle loader + live tool queue) |
| `02-analysis-progress-mobile.png` | `390px` | Analysis in Progress (Mobile) |
| `03-results-desktop.png` | `1440px` | Results (Tool cards + Bit-plane grid + Hex view + Downloads) |
| `03-results-mobile.png` | `390px` | Results (Mobile) |
| `04-history-desktop.png` | `1440px` | Analysis History (24h retention log, search & status stamps) |
| `04-history-mobile.png` | `390px` | Analysis History (Mobile) |
| `05-wiki-article-desktop.png` | `1440px` | Wiki Article (PNG Chunk Forensics & LSB Steganography) |
| `05-wiki-article-mobile.png` | `390px` | Wiki Article (Mobile) |
| `06-cheatsheet-desktop.png` | `1440px` | CTF Steg & Forensics Cheatsheet |
| `06-cheatsheet-mobile.png` | `390px` | CTF Steg & Forensics Cheatsheet (Mobile) |
| `07-error-404-desktop.png` | `1440px` | 404 / Expired Analysis Error |
| `07-error-404-mobile.png` | `390px` | 404 / Expired Analysis Error (Mobile) |
| `08-rate-limited-desktop.png` | `1440px` | 429 Rate-Limited (Cooldown timer & retry guidance) |
| `08-rate-limited-mobile.png` | `390px` | 429 Rate-Limited (Mobile) |
| `09-components-sheet.png` | `1440px` | Complete Component Library (Buttons, 5 Tool States, Stamps, Inputs, Tabs, Toasts) |
| `10-dark-mode-preview.png` | `1440px` | Sumi-e Night Mode Preview (Landing & Results) |
