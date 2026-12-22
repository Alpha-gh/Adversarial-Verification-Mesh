# Web UI Verification Record (`ui/web`)

**Date:** 2026-12-22  
**Branch:** `ui/web`  
**Member A:** Rishow Kunwar ([`@kunwarrishow35`](https://github.com/kunwarrishow35))

---

## 1. Automated Check Results (Fresh Run, 2026-12-22)

| Command | Exit | Result |
|---|---:|---|
| `pnpm --dir web run lint` | 0 | **0 errors, 5 warnings** (`react-refresh/only-export-components`) |
| `pnpm --dir web run typecheck` | 0 | **PASS** (`tsc -b --pretty false`) |
| `pnpm --dir web run test` | 0 | **`15 passed (15)` test files, `48 passed (48)` tests in `10.95s`** |
| `pnpm --dir web run build` | 0 | **PASS** (`2002 modules transformed`, built in `8.90s`; isolated async chunks confirmed below) |
| `pnpm --dir web run test:e2e` | 0 | **`44 passed (1.1m)`** via Windows clean-exit runner `web/scripts/run-e2e.mjs` (includes WCAG 2.2 AA axe checks in light & dark themes) |
| `pnpm --dir web run generate:types` | 0 | Regenerated 6 schema modules; `git diff -w --stat` showed **zero semantic drift** (LF/CRLF line-ending diff only, restored) |

### Chunk Isolation Confirmed in Production Build (`web/dist/assets/`)
- `MeshHero-BkNPYg5l.js` (`548.47 kB` / gzip `142.90 kB`) — `three@0.169.0` + `Inter` isolated to `/`
- `PdfSourceViewer-CDlA6j2K.js` (`504.51 kB` / gzip `151.49 kB`) + `pdf.worker.min-CIqJB0yW.mjs` (`1,271.92 kB`) — `pdfjs-dist` isolated to `/jobs/:jobId/review`
- `index-DybwymCc.js` (`799.77 kB` / gzip `246.24 kB`) — main application bundle
- Playwright isolation tests verify neither `MeshHero` nor `pdf.js` loads on `/check` or `/jobs`.

### Standard Reproduction Commands

```text
pnpm --dir web install
pnpm --dir web run lint
pnpm --dir web run typecheck
pnpm --dir web run test
pnpm --dir web run build
pnpm --dir web run test:e2e
pnpm --dir web run generate:types
```

---

## 2. Screenshots Captured (`docs/ui/screens/`, `1280 px` Light Mode)

- `docs/ui/screens/landing.png` (`/`)
- `docs/ui/screens/submit.png` (`/check`)
- `docs/ui/screens/review.png` (`/jobs/demo-mismatch-002/review`)
- `docs/ui/screens/run.png` (`/jobs/demo-mismatch-002/run`)
- `docs/ui/screens/results.png` (`/jobs/demo-mismatch-002/results`)
- `docs/ui/screens/benchmark.png` (`/benchmark`)

---

## 3. Accessibility & Real-API Status
- **WCAG 2.2 AA (`@axe-core/playwright`):** Zero serious or critical violations across the audited screens (`/check`, `/jobs`, `/jobs/:jobId`, `/jobs/:jobId/run`, `/jobs/:jobId/results`, `/benchmark`, `/methodology`) in both light and dark themes.
- **Reduced motion:** Verified via Playwright (`prefers-reduced-motion switches theme instantly with no wave animation`).
- **Real-API status:** Verified against offline Mock Service Worker (MSW) fixtures only; no local FastAPI server was running during verification.

---

## 4. Known Limitations
1. **Missing `contracts/openapi.json`:** `web/scripts/generate-types.mjs` generates types from `contracts/schema/*.schema.json`; API envelope types await an exported OpenAPI spec (tracked in [ui/api_requests.md](ui/api_requests.md)).
2. **Backend endpoints not yet exposed:** `GET /jobs`, `GET /jobs/{jobId}/claims`, `GET /jobs/{jobId}/verdicts`, `POST /jobs/{jobId}/approve`, `POST /jobs/{jobId}/cancel`, `GET /jobs/{jobId}/events/stream`, `GET /benchmark`, and `GET /health` are served by MSW in demo mode (tracked in [ui/api_requests.md](ui/api_requests.md)).
3. **Verdict spelling mismatch in eval code:** `src/mesh/eval/metrics.py` uses `BUILD_FAILURE` / `UNVERIFIABLE` while the frozen contract uses `BUILD_FAILED` / `UNVERIFIABLE_NO_ARTIFACTS`. The UI maps aliases in `web/src/design/verdicts.ts` and always displays canonical contract names.
4. **Demo-only `localStorage` persistence:** Job approval/cancel overrides and author overlay `status_log` entries persist in `localStorage` only in demo mode; production requires server-side append-only storage.
5. **No benchmark run results committed:** `/benchmark` displays an honest `"No benchmark run recorded yet"` state (`n/a` headline metrics) alongside the two committed golden fixture definitions (`case_valid_control.yaml`, `case_seeded_error.yaml`) marked `"Awaiting run"`.

---

## 5. Evidence (Verifier Commands)

```text
git branch --show-current
git log --no-merges --author="Rishow Kunwar" --oneline ui/web
git shortlog -sne --no-merges ui/web
pnpm --dir web run lint
pnpm --dir web run typecheck
pnpm --dir web run test
pnpm --dir web run build
pnpm --dir web run test:e2e
```

See [ui_contribution.md](ui_contribution.md) for commit hashes, per-directory line counts, and feature map.
