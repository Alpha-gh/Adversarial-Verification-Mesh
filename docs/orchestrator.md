# Orchestrator, CLI, and FastAPI

## Configuration
`load_settings()` reads defaults, an optional TOML file (`--config` or `MESH_CONFIG`), and `MESH_*` environment variables (env vars win).

```toml
runs_dir = "runs"

[stages]
extractor = "mesh.orchestrator.stubs:FakeClaimExtractor"
runner = "mesh.orchestrator.stubs:FakeClaimRunner"
reporter = "mesh.orchestrator.stubs:PlaceholderReporter"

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
Valid transitions:
- `QUEUED -> EXTRACTING | FAILED`
- `EXTRACTING -> AWAITING_APPROVAL | FAILED`
- `AWAITING_APPROVAL -> RUNNING | FAILED`
- `RUNNING -> JUDGED | FAILED`
- `JUDGED -> REPORTED | FAILED`
- `REPORTED`, `FAILED` are terminal.

Every transition is persisted in SQLite (`runs/mesh.db` by default) and appended to `runs/<job_id>/trace.jsonl` (`timestamp`, `from`, `to`, `detail`) with secret redaction.

Per-job directory layout:
- `runs/<job_id>/claims.json`
- `runs/<job_id>/verdicts.json`
- `runs/<job_id>/runs/`
- `runs/<job_id>/report.md`
- `runs/<job_id>/report.html`
- `runs/<job_id>/trace.jsonl`

Jobs resume from their last persisted state: a job interrupted in `RUNNING` resumes from `claims.json` and never repeats extraction.

## CLI
- `mesh extract <arxiv_url>` — validates public `arxiv.org` `abs`/`pdf` URL, extracts claims, pauses at `AWAITING_APPROVAL`.
- `mesh run <job_id> --execute [--approve]` — requires `--execute` plus recorded approval.
- `mesh report <job_id>` — writes `report.md` and `report.html`.
- `mesh rerun` — prints `not implemented yet`.
- `mesh eval` — prints `not implemented yet`.
- `mesh all <arxiv_url> [--execute]` — stops at `AWAITING_APPROVAL` without `--execute`; with `--execute`, records approval, runs, and writes all artifacts.

## FastAPI
Run `uvicorn mesh.api:app`:
- `POST /jobs` (`{"arxiv_url": "..."}`) — validates URL (`400` if invalid), extracts to `AWAITING_APPROVAL` (`201`).
- `GET /jobs/{job_id}` — returns status and trace events (`404` if missing).
- `GET /jobs/{job_id}/report?format=md|html` — returns rendered report (`404` if missing, `409` if not yet generated).
