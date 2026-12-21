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
