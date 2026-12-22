# Mesh Web UI (`web/`)

Frontend workspace for the **Deterministic Claim-to-Code Reproducibility Mesh (`mesh`)** on branch `ui/web`.
It runs fully offline against Mock Service Worker (MSW) fixtures and generated contract types (`contracts/schema/*.schema.json`), with a calm lab-notebook light/dark theme across app screens and an isolated, theme-aware WebGL landing hero at `/`.

## Preview / Screenshots

Captured headless at `1280 px` desktop width in light mode against offline mock fixtures:

### Landing Hero (`/`)
![Mesh landing hero](../docs/ui/screens/landing.png)

### Submit Paper (`/check`)
![Mesh submit paper screen](../docs/ui/screens/submit.png)

### Claims Review (`/jobs/:jobId/review`)
![Mesh claims review screen](../docs/ui/screens/review.png)

### Live Run (`/jobs/:jobId/run`)
![Mesh live run screen](../docs/ui/screens/run.png)

### Results & Verdict Card (`/jobs/:jobId/results`)
![Mesh results and verdict card screen](../docs/ui/screens/results.png)

### Seeded-Error Benchmark (`/benchmark`)
![Mesh benchmark screen](../docs/ui/screens/benchmark.png)

## Routes & Screens

| Route | Screen | Notes |
|---|---|---|
| `/` | Landing hero | Outside `AppShell`; lazy-loaded `three` + `Inter` chunk; static fallback for reduced motion, no WebGL, or `< 600 px`. |
| `/check` | Submit | Segmented arXiv URL / Upload PDF tabs, inline validation, keyboard-accessible drop zone, required consent checkbox. |
| `/jobs` | History | Filterable by verdict, state, and source type with loading, empty, and error states. |
| `/jobs/:jobId` | Job frame | Five-step progress bar, budget meters, pinned commit link, and cancel control. |
| `/jobs/:jobId/review` | Claims review | Expandable rows showing lazy-loaded `pdf.js` or LaTeX grid beside repo file preview; sticky approval gate. |
| `/jobs/:jobId/run` | Live run | Per-claim Phase A (`network: allowlist`) / Phase B (`network: none`) lanes, virtualised log viewer, sparklines, SSE + 2 s polling fallback. |
| `/jobs/:jobId/results` | Results | Summary counts, `VerdictCard`, `ToleranceNumberLine`, neutral hypotheses, local-draft report download, and Author fix drawer. |
| `/benchmark` | Benchmark | Honest `"No benchmark run recorded yet"` state (`n/a` metrics), canonical 4×4 confusion matrix, and filterable golden fixture cases. |
| `/methodology` | Methodology | Four canonical verdicts, tolerance formula, SVG sandbox diagram with text alternative, configurable retention policy, and fairness commitments. |
| `/settings` | Demo controls | Minimal MSW story selector and light/dark theme toggle. |

## Quickstart

Run from the repository root:

```text
pnpm --dir web install
pnpm --dir web run dev             # Vite dev server on http://localhost:5173
pnpm --dir web run lint            # ESLint
pnpm --dir web run typecheck       # Strict TypeScript (tsc -b --pretty false)
pnpm --dir web run test            # Vitest unit & component tests
pnpm --dir web run build           # Production build to web/dist/
pnpm --dir web run test:e2e        # Playwright E2E + axe suite (clean Windows exit)
pnpm --dir web run generate:types  # Regenerate TS types from contracts/schema/
```

## Offline Mock Mode & Bundle Isolation

- **MSW mock mode:** Enabled by default with committed fixtures and scripted SSE events; no backend server or paid API is required. Set `VITE_API_BASE_URL` to target a live FastAPI server.
- **Chunk isolation:** `three@0.169.0` and `@fontsource/inter` load only on `/`. `pdfjs-dist` (with locally bundled worker) loads only when expanding a PDF claim on `/jobs/:jobId/review`.
- **Canonical verdict names:** UI components display `MATCH_WITHIN_TOLERANCE`, `MISMATCH`, `BUILD_FAILED`, and `UNVERIFIABLE_NO_ARTIFACTS`. Eval aliases (`BUILD_FAILURE`, `UNVERIFIABLE`) are mapped in one place (`src/design/verdicts.ts`).

## Documentation

- [docs/ui/web.md](../docs/ui/web.md) — setup, mock mode, type regeneration, and tuning constants
- [docs/ui/audit.md](../docs/ui/audit.md) — screen-by-screen audit, anti-slop checklist, and accessibility status
- [docs/ui/api_requests.md](../docs/ui/api_requests.md) — backend OpenAPI gaps and error-code reconciliation
- [docs/ui_contribution.md](../docs/ui_contribution.md) — git-verified contribution record and commit table
- [docs/ui_verification.md](../docs/ui_verification.md) — fresh verification outputs and known limitations
