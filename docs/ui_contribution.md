# Web UI Contribution Record — Rishow Kunwar (`@kunwarrishow35`)

## Scope
Evidence-based record of the **Mesh Web UI** contribution on branch `ui/web`, derived directly from git history and repository files.

- **Owned UI directories:** `web/` and `docs/ui/`.
- **Git author identity:** Rishow Kunwar ([`@kunwarrishow35`](https://github.com/kunwarrishow35)).
- **Excluded from totals:** merge commits and other team members' commits.

## Commits on `ui/web` (Non-Merge, Member A Only)

| Hash | Date | Subject |
|---|---|---|
| `d1a3130` | 2026-12-21 | `docs(ui): add hero reference screenshot` |
| `dee9289` | 2026-12-21 | `docs(ui): initialize web PRODUCT.md and UI workspace` |
| `c57283a` | 2026-12-21 | `feat(web): scaffold app shell, design system, MSW mock API, and generated types` |
| `2ff1835` | 2026-12-21 | `feat(web): add theme-aware WebGL landing hero and /check submit form` |
| `b6c27ae` | 2026-12-21 | `feat(web): add light-mode hero teal-violet glow, sheen, and theme wave` |
| `cbe0670` | 2026-12-21 | `feat(web): add History, JobFrame, and ClaimsReview with pdf.js and approval gate` |
| `89909a4` | 2026-12-21 | `feat(web): add LiveRun, Results VerdictCards, and AuthorFixDrawer` |
| `5726bd6` | 2026-12-21 | `feat(ui): add benchmark and methodology screens with final audit` |
| `59e705c` | 2026-12-21 | `docs(ui): remove hero reference screenshot` |
| `2436682` | 2026-12-21 | `docs(ui): drop hero reference mention from PRODUCT.md` |

*Total:* **10 non-merge commits** on `ui/web`.

## Files and Lines Changed per UI Directory

Computed from `git log --no-merges --author="Rishow Kunwar" --numstat origin/ui/web`:

| Directory | Distinct Files | Insertions | Deletions |
|---|---:|---:|---:|
| `web/src` | 84 | +12,888 | -521 |
| `web` (root config/docs) | 14 | +4,573 | -11 |
| `web/e2e` | 5 | +659 | -4 |
| `web/public` | 1 | +361 | -0 |
| `web/scripts` | 2 | +140 | -0 |
| `docs/ui` | 6 | +261 | -0 |
| **Total** | **112** | **+18,882** | **-536** |

## Feature & Module Map

| Area | Path | Purpose |
|---|---|---|
| Landing hero | `web/src/features/hero/` | Isolated, lazy-loaded `three@0.169.0` WebGL smoked-glass / paper-glass hero with cursor tilt, shard lift, shatter transition, theme-preset tuning constants (`heroThemes.ts`), and static HTML fallback. |
| Submit | `web/src/features/submit/` | Segmented arXiv / Upload PDF form, inline validation, keyboard-accessible drop zone, consent gate, optional repo URL, and error-code message map supporting both agreed and backend codes. |
| History & Job frame | `web/src/features/{history,job}/` | Filterable job history (`/jobs`) and nested job overview frame (`/jobs/:jobId`) with five-step progress, budget meters, cancel control, and reload state survival. |
| Claims review | `web/src/features/claims/` | Expandable claim rows with lazy-loaded `pdfjs-dist` viewer (exact `bbox` or approximate-position fallback note), LaTeX table grid preview, repo file preview, and sticky approval bar. |
| Live run | `web/src/features/run/` | Per-claim Phase A (`network: allowlist`) / Phase B (`network: none`) lanes, virtualised log viewer (pause/search/copy), SVG CPU/memory sparklines, throttled live region, and SSE + 2 s polling fallback. |
| Results & rebuttal | `web/src/features/{results,rebuttal}/` | Verdict summary strip, `VerdictCard`, `ToleranceNumberLine`, neutral hypotheses, local-draft report fallback labelling, and Author fix drawer with live validation and append-only status timeline. |
| Benchmark & Methodology | `web/src/features/{benchmark,methodology}/` | Honest `"No benchmark run recorded yet"` (`n/a`) benchmark view backed by a strict zero-dependency `?raw` golden-fixture loader; methodology page with canonical verdicts, tolerance example, SVG sandbox diagram + text alternative, retention policy, and fairness commitments. |
| Design system & components | `web/src/{design,components}/` | Lab-notebook light/dark CSS tokens, `0.7 s` circular View Transitions theme wave (respects `prefers-reduced-motion`), canonical verdict alias map (`verdicts.ts`), `VerdictBadge`, and `ToleranceNumberLine`. |
| API & mock layer | `web/src/{api,mocks}/` | Fetch wrapper (`client.ts`), generated TypeScript types from `contracts/schema/*.schema.json` (`api/generated/`), and MSW handlers serving committed fixtures and scripted SSE streams. |
| Tests & tooling | `web/e2e/`, `web/scripts/` | 15 Vitest unit/component test files (48 tests), Playwright + axe E2E specs, type-generator script, and clean-exit Windows Playwright runner (`run-e2e.mjs`). |

## Accessibility, Safety & Design Decisions
- **WCAG 2.2 AA & constructive framing:** No alarm red for `MISMATCH`, colour always paired with icon and text, zero accusatory wording (`fraud`, `fake`, `wrong`, `lie`), reduced motion respected across theme wave and hero fallback.
- **Plain escaped text:** Author-typed overlay values, logs, and tracebacks render strictly as escaped plain text (verified by unit tests).
- **No fabricated numbers:** `/benchmark` reports `n/a` when no harness run exists; browser-generated reports are explicitly labelled `"Local draft generated from this job's verdicts"`.
- **No CDN or secrets:** All fonts (`IBM Plex`, `Source Serif 4`, `Inter`) and the `pdf.js` worker are bundled locally; no API keys live in browser code.
- **Canonical contract alignment:** UI always shows `MATCH_WITHIN_TOLERANCE`, `MISMATCH`, `BUILD_FAILED`, and `UNVERIFIABLE_NO_ARTIFACTS`; eval aliases are mapped in `web/src/design/verdicts.ts` and documented in `docs/ui/api_requests.md`.

## Evidence (Verifier Commands)

```text
git branch --show-current
git log --no-merges --author="Rishow Kunwar" --oneline ui/web
git log --no-merges --author="Rishow Kunwar" --numstat --pretty=format:"" ui/web
git shortlog -sne --no-merges ui/web
pnpm --dir web run test
pnpm --dir web run test:e2e
```

See [ui_verification.md](ui_verification.md) for fresh check results and [ui/web.md](ui/web.md) for developer setup.
