---
name: Mesh
description: Deterministic claim-to-code reproducibility verification — lab notebook meets instrument panel.
colors:
  bg-canvas: "#f7f4ee"
  bg-surface: "#fcfbf8"
  bg-subtle: "#efece4"
  border-hairline: "#d6cfc0"
  border-strong: "#877f71"
  ink-primary: "#1d2024"
  ink-secondary: "#4a5058"
  accent: "#18586b"
  accent-ink: "#ffffff"
  verdict-match-fg: "#135c49"
  verdict-match-bg: "#e2f1ec"
  verdict-mismatch-fg: "#804400"
  verdict-mismatch-bg: "#faf0dd"
  verdict-build-fg: "#583675"
  verdict-build-bg: "#f0e9f6"
  verdict-unverifiable-fg: "#3e4a59"
  verdict-unverifiable-bg: "#ebeff3"
typography:
  heading:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1.875rem"
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: "-0.015em"
  body:
    fontFamily: "IBM Plex Sans, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
  mono:
    fontFamily: "IBM Plex Mono, ui-monospace, monospace"
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.4
    fontFeature: "tnum"
rounded:
  sm: "4px"
  md: "6px"
  lg: "10px"
  pill: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "24px"
  xl: "32px"
components:
  verdict-badge:
    rounded: "{rounded.sm}"
    padding: "4px 10px"
  card:
    backgroundColor: "{colors.bg-surface}"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.md}"
    padding: "16px 20px"
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.accent-ink}"
    rounded: "{rounded.sm}"
    padding: "8px 16px"
---

# Design System: Mesh

## Overview
**Creative North Star: "Lab Notebook Meets Instrument Panel"**

Mesh pairs the quiet authority of an archival research notebook with the precision of a calibrated laboratory instrument. Every operational screen favors warm paper legibility (or deep ink in dark mode), tabular numeric alignment, explicit provenance, and calm neutrality.

> **Isolated Hero Exception (`/` only):** The landing route at `/` sits outside `AppShell` and is explicitly reserved for a theme-aware Facet-style WebGL hero of thick glass shards (`docs/ui/hero-spec.md`). It switches presets with the app theme toggle via a `0.7s` circular View Transitions reveal expanding from the clicked button (instant under `prefers-reduced-motion` or unsupported browsers; zero FOUC on reload): **Paper Glass** in light mode (`#f7f4ee` canvas, ivory/warm-grey shards, thin dark rims, soft shadows, surface-tinting `#1496a8` → `#8462d4` cursor glow AA-capped at `0.35`, boosted green/violet iridescence hover sheen, mineral-teal `#18586b` CTA hover) and **Smoked Glass** in dark mode (`#050507` canvas, `#17171b` shards, additive lavender glow, green `#36d67e` CTA hover, exact `#dcdce0` → `#bdbdc3` headline gradient, muted text lifted for WCAG 2.2 AA). That exception is strictly confined to `/`, lazy-loaded so `three.js` and `Inter` never load on other routes. No glassmorphism or gradient text appear on any other route.

**Key Characteristics:**
- Hairline-bordered flat surfaces with minimal structural shadow (`0 1px 2px`).
- One restrained mineral-teal accent (`#18586b` light / `#74c0d6` dark).
- Colour-blind-safe verdict palette with **no alarm red for mismatches**.
- Bundled local fonts (`Source Serif 4`, `IBM Plex Sans`, `IBM Plex Mono`) — zero CDN loads.

## Colors
Restrained warm neutrals paired with one mineral-teal accent and four distinct, high-contrast verdict pairs.

### Neutral (Light — Warm Lab Paper)
- **Canvas** (`#f7f4ee`), **Surface** (`#fcfbf8`), **Subtle** (`#efece4`), **Hairline** (`#d6cfc0`), **Strong Border** (`#877f71`), **Ink Primary** (`#1d2024`, 14.89:1 on canvas), **Ink Secondary** (`#4a5058`, 7.42:1 on canvas).

### Neutral (Dark — Deep Ink)
- **Canvas** (`#0f1318`), **Surface** (`#161c23`), **Subtle** (`#1e2630`), **Hairline** (`#2d3744`), **Strong Border** (`#687689`), **Ink Primary** (`#eae6df`, 14.98:1 on canvas), **Ink Secondary** (`#adb6c2`, 9.10:1 on canvas).

### Primary Accent
- **Mineral Teal** (`#18586b` light / `#74c0d6` dark): active nav state, primary action buttons, tolerance band outline, focus rings.

### Semantic Verdicts (Colour-Blind Safe, WCAG 2.2 AA)
- **MATCH_WITHIN_TOLERANCE** — Mineral Teal-Green (`#135c49` on `#e2f1ec`, 6.79:1 light / `#6fd3b8` on `#132a24`, 8.44:1 dark) + `CheckCircle2`.
- **MISMATCH** — Warm Ochre / Amber (`#804400` on `#faf0dd`, 6.77:1 light / `#f4bd6e` on `#2e2212`, 9.12:1 dark) + `ArrowLeftRight`. Never red.
- **BUILD_FAILED** — Slate Plum (`#583675` on `#f0e9f6`, 8.04:1 light / `#cfb0ea` on `#261b30`, 8.62:1 dark) + `Terminal`.
- **UNVERIFIABLE_NO_ARTIFACTS** — Neutral Slate (`#3e4a59` on `#ebeff3`, 7.80:1 light / `#bcc6d3` on `#1e252e`, 8.94:1 dark) + `CircleSlash`.

## Typography
- **Headings (`Source Serif 4`):** calm editorial hierarchy for page titles and card headings.
- **Body (`IBM Plex Sans`):** crisp UI copy and navigation.
- **Data & Code (`IBM Plex Mono`, `tabular-nums`):** claim IDs, commit SHAs, verdict codes, tolerances, deltas, and argv commands.

## Layout
- Max content container `1440px`, responsive down to `360px`.
- Persistent demo-mode banner across top; sticky top header carrying `SandboxStatusBar` and theme toggle.
- Left sidebar (`224px`) at `md:` and above; collapsible drawer below `md:`.
- `/` renders outside `AppShell` with zero sidebar or topbar.

## Elevation & Depth
- Hairline-first layering: `1px solid var(--border-hairline)` defines structure; subtle `var(--shadow-xs)` lifts cards off canvas without blur or glow.

## Shapes
- Compact technical radii: `4px` (`sm` buttons/badges/inputs), `6px` (`md` cards/tables), `10px` (`lg`), `9999px` (`pill` sandbox status).

## Components
- **`/` Theme-Aware Hero (`MeshHero`):** Isolated, lazy-loaded WebGL hero outside `AppShell` using bundled `three@0.169.0` and `@fontsource/inter`. Preserves the exact 5-cell live cut geometry, sine drift, cursor repulsion, tilt, hover lift, shatter, four-verdict definitions view, and `"← Back"` sliver shard from `docs/ui/hero-spec.md`. Light preset ("Paper Glass") pulls `#f7f4ee` canvas, ivory/warm-grey shards, ink text, and mineral-teal `#18586b` glow/hover. Dark preset ("Smoked Glass") keeps `#050507` canvas, `#17171b` glass, lavender glow, `#36d67e` CTA hover, and `#dcdce0` → `#bdbdc3` headline gradient, with muted copy raised to clear WCAG 2.2 AA. Includes a static HTML fallback for `prefers-reduced-motion: reduce`, missing WebGL, or viewports `< 600 px`, pauses rendering when the tab is hidden, keeps nav first in Tab order, and maps selectable DOM text onto the panel.
- **`VerdictBadge`:** Icon + human-readable label + secondary monospace contract code (`verdict · reason_code`). Never communicates verdict by colour alone.
- **`ToleranceNumberLine`:** Accessible SVG number line showing reported value pin, effective tolerance band, every individual run plotted as a hollow dot, aggregate value as a filled diamond, dual-scale readout (`91.2%` vs `86.4%`, `Δ -4.8 pp`), and `0–1` normalized tooltips.
- **`SandboxStatusBar`:** Always-visible indicator of Phase A allowlist, Phase B offline sandbox, or Demo offline mode.
- **`BackendDownState`:** Calm recovery card with retry and return-to-demo actions.

## Do's and Don'ts
- **Do** keep every discrepancy phrased constructively with signed deltas and reproducible commands.
- **Do** pair every colour-coded status with an icon and explicit text label.
- **Do** preserve `tabular-nums` on every table column, tolerance band, and metric.
- **Don't** use alarm red for `MISMATCH`.
- **Don't** add glassmorphism, gradient text, emoji icons, fake statistics, or CDN fonts to app screens.
- **Don't** leak the `/` dark WebGL hero aesthetic onto operational screens.
