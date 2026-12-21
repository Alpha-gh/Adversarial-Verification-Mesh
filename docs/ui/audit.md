# Mesh Web UI Audit & Anti-Slop Report

**Branch:** `ui/web`  
**Date:** 2026-12-21  
**Themes audited:** Light (warm paper) and Dark (deep ink)  
**Viewports audited:** `360 px`, `768 px`, `1280 px`

## Unavailable Impeccable Launcher Commands
The Impeccable launcher binary at `C:\Users\kunwa\.impeccable\bin\0.1.51` cannot execute inside the Windows sandbox environment. The following automated commands were **not** run:
- `npx impeccable detect`
- `context`
- `live-server`
- `motion-capture`
- `critique-storage`

In their place, each screen was reviewed manually against the Impeccable playbooks (`audit`, `harden`, `clarify`, `adapt`, `polish`) and the anti-slop checklist below.

## Real-API Probe
A single probe to `http://127.0.0.1:8000/health` timed out (`NOT_REACHABLE`). No local Mesh FastAPI server was running during this audit, so the Playwright main flows were executed against the offline Mock Service Worker (MSW) layer only.

## Screen-by-Screen Quality Pass
| Screen | Route | Audit / Harden / Clarify / Adapt / Polish Notes |
|---|---|---|
| Landing Hero | `/` | Isolated outside `AppShell`; lazy-loaded `three` + `Inter` chunk. Light-mode paper-glass cursor glow and sheen are AA-capped (`>= 4.5:1`). Static HTML fallback for reduced motion, no WebGL, and `< 600 px`. Circular `0.7s` theme-switch wave respects `prefers-reduced-motion`. |
| Submit | `/check` | Segmented arXiv / Upload PDF tabs, inline validation, keyboard-accessible drop zone, required consent checkbox, optional repo URL, sandbox toggle off by default, calm sentences for both agreed and repo error codes. |
| History | `/jobs` | Filterable by verdict, state, and source type; clear loading, empty, and error states; responsive card/list stacking at `360 px`. |
| Job Frame | `/jobs/:jobId` | Paper title, source, repo link with pinned commit, five-step progress indicator, budget meters (`lg:grid-cols-3` avoids cramping at `768 px`), cancel control, reload survival from API state. |
| Claims Review | `/jobs/:jobId/review` | Row expansion shows lazy-loaded `pdf.js` (exact `bbox` or `"highlight position is approximate"` note) or LaTeX grid beside repo file preview; low-confidence warning; `md:sticky` approval bar stays clear on `360 px`; disabled until selection and after approval. |
| Live Run | `/jobs/:jobId/run` | Per-claim lane with Phase A (`network: allowlist`) and Phase B (`network: none`), windowed `VirtualLogViewer` with pause/search/copy, SVG sparkline, elapsed vs timeout, throttled polite live region, SSE + 2 s polling fallback. |
| Results | `/jobs/:jobId/results` | Verdict summary strip, `VerdictCard` with reported vs measured vs signed delta, `ToleranceNumberLine`, "What we ran", escaped traceback, neutral hypotheses (no accusatory terms), `"Local draft generated from this job's verdicts"` fallback report label, Author fix drawer with append-only timeline. |
| Benchmark | `/benchmark` | Honest `"No benchmark run recorded yet"` state with `n/a` headline metrics against targets (zero invented numbers), 4×4 confusion matrix using canonical contract names (`BUILD_FAILED`, `UNVERIFIABLE_NO_ARTIFACTS`), filterable per-case table grounded in `fixtures/case_valid_control.yaml` and `fixtures/case_seeded_error.yaml` marked `"Awaiting run"`. Parse errors surface an explicit `FIXTURE_PARSE_ERROR` alert. |
| Methodology | `/methodology` | Four canonical verdict badges in plain words, tolerance formula with worked example from `case_valid_control.yaml`, inline SVG sandbox diagram with full `<figcaption>` / `<dl>` text alternative, operator-configurable upload retention text, and fairness commitments. |

## Manual Anti-Slop Checklist
- [x] No generic SaaS purple/blue gradient cards or glowing marketing filler on app screens.
- [x] Glassmorphism strictly isolated to the landing hero (`/`) as documented in `web/PRODUCT.md` and `web/DESIGN.md`.
- [x] No identical filler feature-card grids.
- [x] No fake or invented benchmark statistics (`n/a` until a real run exists).
- [x] No emoji icons (Lucide outline icons paired with text everywhere).
- [x] No stock illustrations or external CDN loads (all fonts and `pdf.js` worker bundled locally).
- [x] No alarm red for `MISMATCH`; colour-blind-safe verdict palette always paired with icon and text.
- [x] Zero accusatory language (`fraud`, `fake`, `wrong`, `lie`) — verified by unit tests.
- [x] Canonical contract verdict names (`MATCH_WITHIN_TOLERANCE`, `MISMATCH`, `BUILD_FAILED`, `UNVERIFIABLE_NO_ARTIFACTS`) shown everywhere; eval aliases mapped in `web/src/design/verdicts.ts` and documented in `docs/ui/api_requests.md`.
- [x] Reduced motion respected across theme transitions, hero fallback, and app UI.
