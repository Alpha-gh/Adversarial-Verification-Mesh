# Orchestrator, CLI, and FastAPI

## Configuration
`load_settings()` reads defaults, an optional TOML file (`--config` or `MESH_CONFIG`), and `MESH_*` environment variables (env vars win).

```toml
runs_dir = "runs"

[stages]
extractor = "mesh.orchestrator.stubs:FakeClaimExtractor"
runner = "mesh.orchestrator.stubs:FakeClaimRunner"
reporter = "mesh.reporter:MeshReporter"

[budgets]
max_claims = 3
max_wall_s = 1800.0
max_llm_tokens = 100000

[worker]
max_concurrency = 2
```

Environment overrides: `MESH_CONFIG`, `MESH_RUNS_DIR`, `MESH_DB_PATH`, `MESH_EXTRACTOR`, `MESH_RUNNER`, `MESH_REPORTER`, `MESH_MAX_CLAIMS`, `MESH_MAX_WALL_S`, `MESH_MAX_LLM_TOKENS`, `MESH_MAX_CONCURRENCY`, `MESH_CLAIM_TIMEOUT_S`, `MESH_N_RUNS`, `MESH_CACHE_DIR`.

Swap in real Stage 1/2/3 implementations by updating `[stages]` (or the corresponding `MESH_*` env var). Each loaded object is checked against its `mesh.contracts` Protocol (`ClaimExtractor`, `ClaimRunner`, `Reporter`).

## State Machine & Artifacts
Valid transitions (`src/mesh/orchestrator/states.py`):
- `QUEUED -> EXTRACTING | FAILED | CANCELLED`
- `EXTRACTING -> AWAITING_APPROVAL | FAILED | CANCELLED`
- `AWAITING_APPROVAL -> RUNNING | FAILED | CANCELLED`
- `RUNNING -> JUDGED | FAILED | CANCELLED`
- `JUDGED -> REPORTED | FAILED | CANCELLED`
- `REPORTED`, `FAILED`, `CANCELLED` are terminal.

Every transition is persisted in SQLite (`runs/mesh.db` by default, schema version `5`) and appended to `runs/<job_id>/trace.jsonl` (`timestamp`, `from`, `to`, `detail`) with secret redaction.

Per-job directory layout:
- `runs/<job_id>/claims.json`
- `runs/<job_id>/text_statements.json` (side file; verbatim quotes or empty reason/diagnostic, outside frozen contracts)
- `runs/<job_id>/verdicts.json`
- `runs/<job_id>/runs/`
- `runs/<job_id>/report.md`
- `runs/<job_id>/report.html`
- `runs/<job_id>/trace.jsonl`
- `runs/<job_id>/events.jsonl`
- `runs/<job_id>/status_log.jsonl` (append-only overlay log)
- `runs/<job_id>/input/` (validated uploaded PDFs)

Jobs resume from their last persisted state: a job interrupted in `RUNNING` resumes from `claims.json` and never repeats extraction.

When extraction returns `claims=[]` and non-empty `skipped` (for example, a paper with no public GitHub repository), the orchestrator auto-finalizes the job (`AWAITING_APPROVAL -> RUNNING -> JUDGED -> REPORTED`) with `runner_kind="none"`, zero execution events, and a `"Reproducibility report: no code was run"` report.

## CLI
- `mesh extract <arxiv_url>` or `mesh extract --pdf <path> [--arxiv-id <id> | --confirm-public] [--repo-url <github_url>]` — validates input, extracts claims, pauses at `AWAITING_APPROVAL`. (`--repo-url` and `--confirm-public` are accepted only with `--pdf`.)
- `mesh run <job_id> --execute [--approve] [--runner stub|sandbox]` — requires `--execute` plus recorded approval.
- `mesh report <job_id>` — writes `report.md` and `report.html`.
- `mesh rerun --overlay <yaml> --job <job_id>` — validates and submits a YAML overlay; waits for explicit approval before running.
- `mesh approve <overlay_id>` / `mesh reject <overlay_id>` — approves (runs derived `Claim`) or rejects a submitted overlay.
- `mesh events <job_id> [--since-seq N]` — prints recorded events from `runs/<job_id>/events.jsonl`.
- `mesh eval` — runs the benchmark evaluation harness and writes `eval_report.json` and `eval_report.md` (defaults to `--self-test`).
- `mesh all <arxiv_url> [--execute]` (or `--pdf <path>`) — stops at `AWAITING_APPROVAL` without `--execute`; with `--execute`, records approval, runs, and writes all artifacts.

## FastAPI
Run `uvicorn mesh.api:app` (all routes mounted under `/api`; full schema exported to `contracts/openapi.json`):
- `GET /api/health`, `GET /api/config` (includes `runner_kind`, `runner_available`, `runner_detail`)
- `GET /api/jobs`, `POST /api/jobs`, `POST /api/jobs/upload`, `GET /api/jobs/{job_id}`
- `GET /api/jobs/{job_id}/claims`, `GET /api/jobs/{job_id}/verdicts`, `GET /api/jobs/{job_id}/report?format=md|html`
- `GET /api/jobs/{job_id}/missing-deps` — static analysis of undeclared imports at pinned commit
- `GET /api/jobs/{job_id}/source/pdf` (stored uploads only), `GET /api/jobs/{job_id}/source/tables`, `GET /api/jobs/{job_id}/repo/file?path=...`
- `POST /api/jobs/{job_id}/approve` (enqueues approved job on single-worker background executor; accepts `install_missing_deps`), `POST /api/jobs/{job_id}/cancel`
- `GET /api/jobs/{job_id}/events?since_seq=N`, `GET /api/jobs/{job_id}/events/stream` (SSE with `Last-Event-ID` replay)
- `GET /api/benchmark`
- `POST /api/jobs/{job_id}/overlays`, `GET /api/jobs/{job_id}/overlays`, `POST /api/overlays/{overlay_id}/approve`, `POST /api/overlays/{overlay_id}/reject` (YAML-only; other content types return `415`)
