# Mesh Web UI (`web/`)

This document covers local development, build, mock mode, type regeneration, chunk isolation, and key tuning constants for the Mesh web application.

## Prerequisites
- Node.js 20+
- `pnpm` (locked in `web/package.json`)

## Common Commands
Run from the repository root with `--dir web` (or `cd web` first):

```powershell
pnpm --dir web install
pnpm --dir web run dev          # Vite dev server on http://localhost:5173
pnpm --dir web run lint         # ESLint
pnpm --dir web run typecheck    # Strict TypeScript (tsc -b --pretty false)
pnpm --dir web run test         # Vitest unit & component tests
pnpm --dir web run build        # Production build to web/dist/
pnpm --dir web run test:e2e     # Playwright suite via Windows clean-exit runner
```

On Windows, always use `pnpm run test:e2e` (`web/scripts/run-e2e.mjs`), which terminates `vite preview` cleanly using `taskkill /T /F` after Playwright exits.

## Offline Mock Mode
By default in development and Playwright previews, Mock Service Worker (`web/src/mocks/`) intercepts all API requests and serves committed fixture content plus scripted SSE events for the demo stories. No backend or paid API is required.

- Switch demo story or simulate backend-down state in `/settings` (stored in `localStorage` under `mesh-demo-*`).
- Demo job overrides (`approved`, `cancelled`) and author overlay `status_log` entries persist in `localStorage` **only in demo mode**.
- Set `VITE_API_BASE_URL` to point at a live FastAPI server instead of same-origin MSW routes.
- Set `VITE_UPLOAD_RETENTION_TEXT` to display the operator's exact uploaded-file retention policy on `/methodology`.

## Regenerating API Types
Contract types live in `web/src/api/generated/` and are generated from `contracts/schema/*.schema.json` using `json-schema-to-typescript`:

```powershell
pnpm --dir web run generate:types
```

Verify zero drift against committed contracts with `git status` after running. Once `contracts/openapi.json` is exported by Member C, `generate:types` can switch to OpenAPI codegen (tracked in `docs/ui/api_requests.md`).

## Bundle & Chunk Isolation
- **`three@0.169.0` & `@fontsource/inter`** live strictly inside `web/src/features/hero/` and are lazy-loaded only on `/`.
- **`pdfjs-dist`** (with its worker bundled locally via `?url`) lives strictly inside `web/src/features/claims/PdfSourceViewer.tsx` and is lazy-loaded only when expanding a PDF claim on `/jobs/:jobId/review`.

## Canonical Verdict Names
The UI always displays the frozen contract verdict names:
- `MATCH_WITHIN_TOLERANCE`
- `MISMATCH`
- `BUILD_FAILED`
- `UNVERIFIABLE_NO_ARTIFACTS`

Any legacy/eval spelling (such as `BUILD_FAILURE` or `UNVERIFIABLE` from `src/mesh/eval/metrics.py`) is mapped in one place: `EVAL_VERDICT_ALIASES` in `web/src/design/verdicts.ts`.

## Tuning Constants
| Constant | File | Purpose |
|---|---|---|
| `LIGHT_GLOW_TEAL_HEX`, `LIGHT_GLOW_VIOLET_HEX` | `web/src/features/hero/heroThemes.ts` | Light-mode hero cursor tint colours |
| `LIGHT_GLOW_TINT_STRENGTH`, `LIGHT_GLOW_TEXT_SAFE_CAP` | `web/src/features/hero/heroThemes.ts` | AA-capped tint strength (max `0.35` keeps >= 4.5:1 text contrast) |
| `LIGHT_IRIDESCENCE_BASE`, `LIGHT_IRIDESCENCE_HOVER` | `web/src/features/hero/heroThemes.ts` | Paper-glass iridescence range |
| `LIGHT_ENV_INTENSITY_BASE`, `LIGHT_ENV_INTENSITY_HOVER` | `web/src/features/hero/heroThemes.ts` | Environment reflection intensity on shards |
| `LIGHT_CLEARCOAT`, `LIGHT_CLEARCOAT_ROUGHNESS`, `LIGHT_SPECULAR_INTENSITY`, `LIGHT_ROUGHNESS`, `LIGHT_SHEEN_BOOST_HOVER` | `web/src/features/hero/heroThemes.ts` | Paper-glass physical material & hover sheen |
| `WAVE_DURATION_MS` (`700`) | `web/src/design/theme.tsx` | Circular View Transitions theme-switch wave duration |
| `LOW_CONFIDENCE_THRESHOLD` (`0.85`) | `web/src/features/claims/ClaimsReviewPage.tsx` | Threshold for low-confidence PDF highlight warning |
| `MAX_PDF_BYTES` | `web/src/features/submit/SubmitPage.tsx` | Client-side PDF upload size guard |
| `POLL_INTERVAL_MS` (`2000`) | `web/src/features/run/useJobEventStream.ts` | Polling fallback interval when SSE stream is unavailable |
