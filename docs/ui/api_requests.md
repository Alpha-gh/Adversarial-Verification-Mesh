# UI API Requests & OpenAPI Gaps

This file records API contract gaps discovered while scaffolding `web/` against `contracts/` and `src/mesh/api/app.py`. It is the hand-off list for Member C.

## 1. Missing `contracts/openapi.json`
- **Status:** `contracts/openapi.json` does **not** exist yet in the repository (only `contracts/schema/*.schema.json` exist for the six Pydantic contract models).
- **Current UI approach:** `web/scripts/generate-types.mjs` generates TypeScript types directly from `contracts/schema/*.schema.json` using `json-schema-to-typescript` into `web/src/api/generated/`. No API endpoint envelope types are hand-written as contract files; the MSW mock API mirrors the route shapes observed in `src/mesh/api/app.py`.
- **Request:** Export FastAPI's OpenAPI document (`app.openapi()`) to `contracts/openapi.json` (and add a CI drift check similar to `export_schema --check`) so `web/` can switch to `openapi-typescript` (or `orval`).

## 2. Endpoints / Fields Needed by the 9 UI Screens
| Gap | Current Backend State (`src/mesh/api/app.py`) | Needed by UI |
|---|---|---|
| `GET /jobs` (History list) | Not exposed yet (only `POST /jobs`, `POST /jobs/upload`, `GET /jobs/{job_id}`). | History screen (`/jobs`) needs paginated job list with `job_id`, `arxiv_id` / `title`, `source_kind`, `state`, verdict summary counts, `created_at`. |
| `GET /jobs/{job_id}/claims` | Not exposed (only `artifact_dir` path returned). | Review screen (`/jobs/:jobId/review`) needs JSON `ClaimsFile` directly. |
| `GET /jobs/{job_id}/verdicts` | Not exposed (only `/report?format=md|html`). | Results (`/jobs/:jobId/results`) and Claim Detail (`/jobs/:jobId/results/:claimId`) need JSON `VerdictsFile` directly. |
| `POST /jobs/{job_id}/approve` & `POST /jobs/{job_id}/run` | Execution/approval endpoints not exposed on FastAPI yet (CLI only). | Review approval gate and Run screen trigger. |
| `GET /benchmark` | Not exposed on FastAPI yet (`mesh eval` writes files). | Benchmark screen (`/benchmark`). |
| `GET /health` | Not exposed yet. | Clean backend-down detection before job submission. |
| Typed error codes | FastAPI returns `{"detail": "..."}` strings without structured machine error codes. | Scanned PDF error (`NO_TEXT_LAYER`), `NO_REPO`, `INVALID_URL`, `PRIVATE_REPO`, `RATE_LIMITED`, `BUDGET_EXCEEDED` need structured `{ "code": string, "detail": string }`. |
| Event payload schema | `contracts/schema/` has no JSON Schema for `src/mesh/contracts/events.py` (`phase_started`, `claim_started`, `resource_sample`, `verdict_ready`). | Export `events.schema.json` (or include inside `openapi.json`) so `/jobs/:jobId/run` uses generated event types. |
| CORS configuration | Not configured in `create_app()`. | Allow configured dev origins (`http://localhost:5173`) or confirm same-origin proxy deployment. |

## 3. Error Code Reconciliation (Agreed Upload Contract vs. Repo Exceptions)
`web/src/features/submit/errorMessages.ts` currently maps **both** sets plus a calm generic fallback so the UI stays resilient regardless of which code string the backend emits. Please reconcile to one canonical `{ "code": string, "detail": string }` enum in `openapi.json`:

| Agreed Upload Contract Code | Repo / Stage 1 Counterpart Observed | Difference / Action Needed from Member C |
|---|---|---|
| `NOT_PDF` | `INVALID_PDF` (from `PdfIntakeError` / magic bytes) | Naming mismatch — pick `NOT_PDF` or `INVALID_PDF` as the canonical code. |
| `FILE_TOO_LARGE` | `PDF_TOO_LARGE` (`PdfTooLargeError`, HTTP 413) | Naming mismatch — pick `FILE_TOO_LARGE` or `PDF_TOO_LARGE` as canonical. |
| `NO_TEXT_LAYER` | `NO_TEXT_LAYER` (Stage 1 scanned PDF error) | Matches; expose explicitly in FastAPI HTTP 400 JSON body instead of string `detail`. |
| `PDF_PARSE_FAILED` | Generic `PdfIntakeError` string message | Emit structured `PDF_PARSE_FAILED` when parsing fails. |
| `UPLOAD_DISABLED` | Not yet emitted in `src/mesh/api/app.py` | Add feature-flag response code when uploads are turned off. |
| `CONSENT_REQUIRED` | `PUBLIC_CONFIRMATION_REQUIRED` (`PublicConfirmationRequiredError`) | Naming mismatch — align to `CONSENT_REQUIRED` or `PUBLIC_CONFIRMATION_REQUIRED`. |
| `INVALID_URL` | `InvalidInputURLError` (HTTP 400 string) | Emit structured `INVALID_URL` for malformed arXiv or GitHub URLs. |
| `NOT_ARXIV` | Collapsed under `InvalidInputURLError` | Distinguish non-arXiv URLs with `NOT_ARXIV` so UI can suggest Upload PDF tab. |
| `BUDGET_EXCEEDED` | `BudgetExceededError` (currently suppressed in `create_job` / `upload_job`) | Expose `BUDGET_EXCEEDED` instead of silently suppressing when budget stops extraction. |
| `EXECUTE_DISABLED` | Not yet exposed (execution not triggered by API) | Reserve for opt-in `execute: true` when sandbox execution is disabled on host. |
| *(no agreed code)* | `PDF_ENCRYPTED` | Add to canonical contract so encrypted PDFs give a clear password-removal hint. |
| *(no agreed code)* | `PDF_PAGE_LIMIT` | Add to canonical contract (200-page safety limit). |
| *(no agreed code)* | `HASH_MISMATCH` | Add to canonical contract for optional supplied `source_sha256` verification. |
| *(no agreed code)* | `NO_REPO` | Already used in `ClaimsFile.skipped`; confirm whether intake also returns it at job level. |
| *(no agreed code)* | `PRIVATE_REPO` | Distinguish private/internal repos from malformed URLs. |
| *(no agreed code)* | `RATE_LIMITED` | Map `GitHubRateLimitError` / Gemini 429 exhaustion (HTTP 403/429) to `RATE_LIMITED`. |
| *(no agreed code)* | `BACKEND_DOWN` | Client-side network/fetch failure sentinel used by `web/src/api/client.ts`. |

## 4. Additional `POST /jobs` / `POST /jobs/upload` Form Fields Used by `/check`
- `repo_url` (optional string) — already accepted on `POST /jobs/upload`; please also accept optionally on `POST /jobs`.
- `confirm_public` (boolean) — already accepted on `POST /jobs/upload`; please also accept on `POST /jobs`.
- `execute` (boolean, default `false`) — UI sends this opt-in toggle from `/check` so extraction stops at `AWAITING_APPROVAL` by default.

## 5. Endpoints & Fields Needed by History, Job Frame, and Claims Review
| Gap | Current Backend State | Needed by UI |
|---|---|---|
| `POST /jobs/{jobId}/approve` | Not exposed yet on FastAPI. | Approval gate accepts `{ "selected_claim_ids": string[] }` (reject empty list with HTTP 400 `NO_CLAIMS_SELECTED`), persists `approved`, `approved_at`, `approved_by`, `selected_claim_ids`, and appends to `trace`. |
| `POST /jobs/{jobId}/cancel` | Not exposed yet on FastAPI. | Transitions active/awaiting job to `CANCELLED`, stops any pending run, and appends to `trace`. |
| `GET /jobs/{jobId}/source/pdf` | Exposed as `GET /api/jobs/{job_id}/source/pdf` in `src/mesh/api/app.py:852-868`, serving only `runs/<job_id>/input/*.pdf`. | **UI fix applied** (`PdfSourceViewer.tsx` now prepends `getApiBaseUrl()`). **Remaining API gap (for Member C):** jobs without a stored upload in `runs/<job_id>/input/` (e.g., arXiv URL jobs) return HTTP `404` `{"code": "NOT_FOUND", "detail": "No stored PDF available for job <job_id>."}`. Request: `GET /api/jobs/<job_id>/source/pdf` with `Accept: application/pdf`. (No specific real `job_id` was supplied with the report; `<job_id>` placeholder recorded.) Please stream fetched arXiv PDFs as well if PDF preview should work for URL-started jobs. UI now shows `"PDF preview unavailable"` and falls back to `LatexTablePreview`. |
| `GET /jobs/{jobId}/source/tables` | Not exposed yet. | Returns parsed LaTeX table grids (`{ tables: [{ table_id, label, caption, column_headers, row_headers, cells: [{ row, col, text, is_bold, claim_id }] }] }`) for exact table-cell highlighting. |
| `GET /jobs/{jobId}/repo/file?path=...` | Not exposed yet. | Returns bounded plain-text read-only preview of the repo file referenced by `claim.entry.argv` at the pinned commit SHA (`{ path, commit, repo_url, content, truncated }`). |
| `paper_ref.page_number` & `paper_ref.bbox` | Not in frozen `Claim` contract v1.0 / v1.1. | Optional `page_number` (1-indexed) and `bbox` (`[x0, y0, x1, y1]` in PDF user-space points) so `pdf.js` highlights the exact rectangle instead of falling back to approximate text matching. |
| Job list & budget fields | `GET /jobs` missing; `JobStatusResponse` lacks `budget`, `file_name`, `repo`, `primary_verdict`, `selected_claim_ids`, `cancelled`. | History filtering (verdict, state, source) and Job Frame reload reconstruction (`llm_tokens_used`, `llm_tokens_cap`, `llm_cost_usd`, `llm_cost_cap_usd`, `wall_time_cap_s`). |
| Per-claim cost/time estimates | Not in `Claim` contract. | Optional `estimated_cost_usd` and `estimated_time_s` for the sticky approval bar; currently UI derives caps honestly from `entry.timeout_s` and `extraction_trace.cost`. |

## 6. Endpoints & Requirements for Live Run, Results & Author Fix Drawer
| Gap | Current Backend State | Needed by UI |
|---|---|---|
| `GET /jobs/{jobId}/events/stream` | Not exposed yet (only polled `GET /jobs/{jobId}/events?since_seq=`). | Server-Sent Events (`text/event-stream`) stream replaying full history from `seq=0` (honouring `Last-Event-ID`). UI falls back to 2-second polling on `/events?since_seq=...` when SSE is unavailable or disconnects. |
| `log_line` & `resource_sample` event schemas | `events.py` is not exported as JSON Schema. | Standardise `{ seq, type, timestamp, claim_id?, payload }` including `phase_started` (`phase: "A_install" \| "B_run"`, `network: "allowlist" \| "none"`), `claim_started`, `resource_sample` (`cpu_pct`, `mem_mb`, `elapsed_s`, `timeout_s`), `log_line` (`stream`, `line`), and `verdict_ready`. |
| Append-only server-side overlay & status log | Mock API persists overlays and `status_log` in `localStorage` **only in demo mode**. | The real API must persist overlays and the **append-only** status log server-side so earlier verdicts and submission/approval events are immutable and survive reloads across devices. |
| Overlay re-run linkage | `POST /overlays/{overlayId}/approve` exists on FastAPI. | Confirm response shape and link re-run verdict records back to `overlay_id` while keeping the original verdict immutable. |

## 7. Benchmark Endpoint & Verdict Name Reconciliation
| Gap | Current Backend / Eval State | Needed by UI / Action for Member C |
|---|---|---|
| `GET /benchmark` | Not exposed yet on FastAPI (`src/mesh/eval/metrics.py` computes `EvalMetrics` in Python). | Return `{ metrics: { true_mismatch_recall, false_alarm_rate, build_recovery_rate, mean_cost_usd, mean_runtime_s } \| null, confusion_matrix \| null, cases: [...], ran_at: string \| null, is_demo: boolean }`. Return `"n/a"` for any zero-denominator metric and `metrics: null` when no run exists. |
| `BUILD_FAILURE` vs `BUILD_FAILED` | `src/mesh/eval/metrics.py` uses `BUILD_FAILURE` in `VERDICT_ORDER`, while the frozen contract (`Verdict.verdict`) uses `BUILD_FAILED`. | UI always displays `BUILD_FAILED` and maps `BUILD_FAILURE` in `web/src/design/verdicts.ts` (`EVAL_VERDICT_ALIASES`). Please align `src/mesh/eval/metrics.py` to `BUILD_FAILED`. |
| `UNVERIFIABLE` vs `UNVERIFIABLE_NO_ARTIFACTS` | `src/mesh/eval/metrics.py` uses `UNVERIFIABLE` in `VERDICT_ORDER`, while the frozen contract (`Verdict.verdict`) uses `UNVERIFIABLE_NO_ARTIFACTS`. | UI always displays `UNVERIFIABLE_NO_ARTIFACTS` and maps `UNVERIFIABLE` in `web/src/design/verdicts.ts` (`EVAL_VERDICT_ALIASES`). Please align `src/mesh/eval/metrics.py` to `UNVERIFIABLE_NO_ARTIFACTS`. |
