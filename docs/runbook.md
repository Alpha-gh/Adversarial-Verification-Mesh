# `mesh` Runbook

## Clean-Clone Quickstart
Requires **Python 3.11** and `uv`.

```text
git clone https://github.com/Alpha-gh/Adversarial-Verification-Mesh.git
cd Adversarial-Verification-Mesh
uv sync --frozen
uv run ruff check .
uv run mypy src/mesh/contracts
uv run lint-imports
uv run python -m mesh.contracts.export_schema --check
uv run pytest -q
```

Run an end-to-end stub job:

```text
uv run mesh all https://arxiv.org/abs/2401.01234 --execute
uv run mesh all --pdf fixtures/sample_arxiv_paper.pdf --execute
uv run mesh eval --limit 3 --output-dir runs/eval
```

## Input Modes
`mesh extract` and `mesh all` accept **exactly one** input per job:

1. **Public arXiv URL**: `http(s)://arxiv.org/abs/<id>` or `/pdf/<id>[.pdf]` (modern and old-style IDs). Non-arXiv hosts, local paths, credentials, queries, and traversal are rejected before any extractor or LLM call.
2. **Uploaded arXiv PDF**: `--pdf paper.pdf` (CLI) or `POST /jobs/upload` (multipart API). Only page 1 text is read to find the `arXiv:...` identifier stamp; if absent, pass `--arxiv-id <id>` (validated by format only). Uploads are stored under `runs/<job_id>/input/` with SHA-256 recorded in `trace.jsonl`.

### PDF Upload Limits (configurable via `[pdf]` TOML or env vars)
| Setting | Env Var | Default |
| --- | --- | --- |
| `max_bytes` | `MESH_PDF_MAX_BYTES` | `20971520` (20 MB) |
| `max_pages` | `MESH_PDF_MAX_PAGES` | `200` |
| `parse_timeout_s` | `MESH_PDF_PARSE_TIMEOUT_S` | `15.0` s *(orchestrator intake; Stage 1 `PdfGuardSettings.parse_timeout_s` defaults to `60.0` s)* |

## Configuration & Stage Registry
Settings load with precedence: defaults < optional TOML file (`--config` or `MESH_CONFIG`) < `MESH_*` environment variables.

Swap stub stages for real Member A/B implementations by setting:
- `MESH_EXTRACTOR` / `[stages].extractor` (default `mesh.orchestrator.stubs:FakeClaimExtractor`)
  - Real Stage 1 extractor factory: `MESH_EXTRACTOR=mesh.orchestrator.real_stages:build_extractor` (or alias `MESH_EXTRACTOR=real`). Do **not** point `MESH_EXTRACTOR` directly at `mesh.extractor.extractor:ArxivClaimExtractor`, because it requires constructor arguments (`fetcher`, `recon_client`, `llm_client`).
  - Required env vars for live/record mode: `GEMINI_API_KEY` and `GEMINI_MODEL`. Missing either fails fast with a clear `ConfigError` (no traceback).
  - Optional offline replay env vars: `MESH_LLM_MODE=replay` and `MESH_LLM_CASSETTE=<path-to-cassette.json>` (no `GEMINI_API_KEY` required in replay mode).
  - Routing note: when `--pdf` is passed together with `--arxiv-id` (or the PDF has an `arXiv:` stamp on page 1), the job is stored as `source_kind="arxiv"` and `extract_job()` currently calls `extract(job.arxiv_url)` (ignoring the stored PDF and any `--repo-url`). Only non-arXiv PDFs (`--confirm-public`, no `--arxiv-id`) call `extract_pdf()`.
- `MESH_RUNNER` / `[stages].runner` (default `mesh.orchestrator.stubs:FakeClaimRunner`)
- `MESH_REPORTER` / `[stages].reporter` (default `mesh.reporter:MeshReporter`)

Other key env vars: `MESH_RUNS_DIR`, `MESH_DB_PATH`, `MESH_MAX_CLAIMS`, `MESH_MAX_WALL_S`, `MESH_MAX_LLM_TOKENS`, `MESH_MAX_CONCURRENCY`.

## CLI & API Overview
- **CLI**: `extract`, `run --execute [--approve]`, `report`, `rerun --overlay <yaml> --job <id>`, `approve <overlay_id>`, `reject <overlay_id>`, `events <job_id> [--since-seq N]`, `eval`, `all [--execute]`.
- **FastAPI** (`uvicorn mesh.api:app`, all routes mounted under `/api`):
  - `GET /api/health`, `GET /api/config`, `GET /api/benchmark`
  - `GET /api/jobs`, `POST /api/jobs` (JSON URL), `POST /api/jobs/upload` (multipart PDF), `GET /api/jobs/{job_id}`
  - `GET /api/jobs/{job_id}/claims`, `GET /api/jobs/{job_id}/verdicts`, `GET /api/jobs/{job_id}/report?format=md|html` *(downloaded in the browser via `fetch` + `Blob` as `mesh-report-<job_id>.md` / `.html`; formatted HTML renders in `<iframe sandbox="" srcDoc=...>`)*, `GET /api/jobs/{job_id}/missing-deps`
  - `GET /api/jobs/{job_id}/source/pdf` (stored uploads only), `GET /api/jobs/{job_id}/source/tables`, `GET /api/jobs/{job_id}/repo/file?path=...`
  - `POST /api/jobs/{job_id}/approve` (runs selected claims on single-worker background executor), `POST /api/jobs/{job_id}/cancel`
  - `GET /api/jobs/{job_id}/events?since_seq=N`, `GET /api/jobs/{job_id}/events/stream`
  - `POST /api/jobs/{job_id}/overlays`, `GET /api/jobs/{job_id}/overlays`, `POST /api/overlays/{overlay_id}/approve`, `POST /api/overlays/{overlay_id}/reject` (YAML-only; other content types return `415`)

## Run Events (`events.jsonl`)
Each job records optional progress events emitted by the Stage 2 runner into `runs/<job_id>/events.jsonl`.
- **Event shape**: JSON object with keys `seq` (non-negative int), `ts` (non-empty string), `type` (non-empty string), `claim_id` (`str | null`), and `payload` (JSON value).
- **Typed payload contracts (`src/mesh/contracts/events.py`)**:
  - `phase_started`: `{"phase": "A_install" | "B_run", "network": "allowlist" | "none"}`
  - `claim_started`: `{"argv": ["..."]}`
  - `resource_sample`: `{"cpu_pct": float, "mem_mb": float, "elapsed_s": float, "timeout_s": float}`
  - `verdict_ready`: `{"verdict": VerdictKind, "reason_code": ReasonCode}`
  - Orchestrator failure event: `job_failed` (`{"error_code": "RUNNER_NOT_CONFIGURED", "detail": "..."}`). Unknown event types are also accepted and stored without error.
- **Runner configuration & selection**:
  - `ClaimRunner` stays frozen; the orchestrator passes `event_sink=<JsonlRunEventSink>` at construction time only when accepted, and calls optional `configure_job(repo, job_id, runs_root)` after loading `claims.json` on both normal runs and overlay reruns.
  - `RunnerNotConfiguredError` fails the job (`state=FAILED`, `job_failed` event with `error_code="RUNNER_NOT_CONFIGURED"`) and is never converted into a skipped/UNVERIFIABLE claim.
  - Default runner is `stub` (`mesh.orchestrator.stubs:FakeClaimRunner`). Select Member B's real runner via `MESH_RUNNER=sandbox` (or `mesh.runner:SandboxClaimRunner`), `[stages].runner = "sandbox"`, or CLI `--runner sandbox`. If Docker is unavailable when the real runner is chosen, `mesh` fails immediately with a clear error message.
- **Safety guarantees**: the sink never raises into the runner; malformed events are logged and skipped; payloads exceeding 4,096 UTF-8 bytes are truncated into `{"truncated": true, "original_bytes": ..., "preview": "..."}`; secret-bearing keys and common token patterns are redacted.
- **CLI**: `mesh events <job_id> [--since-seq N]`
- **API**: `GET /api/jobs/{job_id}/events?since_seq=N` (and SSE `GET /api/jobs/{job_id}/events/stream`)

## Stage 2 Dependencies
Added to `pyproject.toml` for Member B's Stage 2 sandbox runner and assertion judge:
- **Runtime**:
  - `docker` — Docker SDK for Python used to manage ephemeral two-phase sandbox containers.
  - `jsonpath-ng` — JSONPath parser used by the judge to extract structured metric values from command output.
- **Dev**:
  - `hypothesis` — property-based testing library used for the tolerance engine.
  - `types-docker` — mypy type stubs for the `docker` SDK.
- **Tooling notes**:
  - `[tool.mypy.overrides]` sets `ignore_missing_imports = true` for `jsonpath_ng` and `jsonpath_ng.*` because it ships no type stubs; strict mode on `mesh.contracts` is unchanged.
  - `[tool.ruff.lint.isort]` sets `known-third-party = ["docker"]` so the repository's `docker/` folder is not mistaken for the third-party `docker` package.

## Security & Docker Tests (GitHub-Hosted Ubuntu Runner)
The sandbox containment and Docker tests are **deselected by default** via `addopts = "-m 'not docker and not network'"` in `pyproject.toml`, and `tests/security` must not run on a developer laptop. Run them on a disposable GitHub-hosted Ubuntu VM via the manual workflow `.github/workflows/security-docker.yml`:
1. Open **Actions → Security & Docker Sandbox Tests → Run workflow** (uses `workflow_dispatch` only, `permissions: contents: read`, `persist-credentials: false`, `timeout-minutes: 30`, no secrets or API keys).
2. The job sets `MESH_REQUIRE_DOCKER=1`, verifies `docker info`, builds `mesh/sandbox-py310:latest`, `mesh/sandbox-py311:latest`, `mesh/sandbox-py312:latest`, and `mesh/egress-proxy:latest`, then runs:
   - `tests/security` (`-o addopts="" -m "not network"`): must collect **at least 67** tests.
   - All `@pytest.mark.docker` tests repo-wide (`-o addopts="" -m docker`): must collect **at least 14** tests.
3. Logs and JUnit XMLs are uploaded as the `security-docker-logs` artifact (14-day retention).
4. The summary step writes collected/passed/failed/errored/skipped counts plus the name and reason of every skipped, failed, or errored test to stdout and `$GITHUB_STEP_SUMMARY`, and **fails the job** if either suite is under-collected or has any skipped, failed, or errored test.
5. **Difference from rootless design:** GitHub-hosted `ubuntu-latest` runs **rootful** Docker Engine (`/var/run/docker.sock`) rather than rootless Docker (`$XDG_RUNTIME_DIR/docker.sock`). Sandbox containers still execute as unprivileged `USER 10001:10001` with `network_mode=none` / internal proxy network, read-only rootfs, dropped capabilities, `pids_limit`, `mem_limit`, and no host or socket mounts. Running on a disposable, credential-free VM mitigates the broader rootful daemon risk.

## End-to-End Real Paper Run (GitHub-Hosted Ubuntu Runner)
Run the full real pipeline (`mesh extract` → `mesh run --approve --execute --runner sandbox` → `mesh report`) for a single paper via the manual workflow `.github/workflows/e2e-paper.yml`:
1. Add the repository secret `GEMINI_API_KEY` in GitHub (**Settings → Secrets and variables → Actions**).
2. Open **Actions → End-to-End Paper Verification → Run workflow** (`workflow_dispatch` only, `permissions: contents: read`, `persist-credentials: false`).
3. Inputs:
   - `arxiv_url` (default `https://arxiv.org/abs/1902.07153`): validated strictly as `https://arxiv.org/abs/<id>` before any step sees the key.
   - `gemini_model` (default `gemini-3.5-flash`): validated strictly against `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$` before any step sees the key.
4. **Two-job secret isolation**:
   - **Job 1 (`extract`, timeout 15 min):** validates inputs first, then passes `GEMINI_API_KEY` only to the single `mesh extract` step (invoked with `uv run --no-sync` so no package build/resolution runs while the key is in env). No untrusted target repo code runs in Job 1. Before uploading `e2e-extracted-job` (7-day retention), a stdlib scan checks every file in `/tmp/mesh-e2e-runs/` for the key (raw, JSON-escaped, and URL-encoded forms) and blocks upload if a match is found.
   - **Job 2 (`run-and-report`, timeout 45 min):** has **zero secrets**. It downloads `e2e-extracted-job` to `/tmp/mesh-e2e-runs`, verifies `mesh.db` and stored `jobs.artifact_dir` match `/tmp/mesh-e2e-runs/<job_id>`, builds the four sandbox/proxy images, approves and runs Stage 2 with `--runner sandbox`, generates Stage 3 reports, and uploads `e2e-pipeline-artifacts` (14-day retention) even on failure.
5. **Input interpolation & handoff caveats**: workflow inputs and job outputs are passed exclusively via `env:` and quoted shell variables (never interpolated directly inside `run:`). Both jobs use fixed `--runs-dir /tmp/mesh-e2e-runs` so `mesh.db` travels with the job folder and stored absolute `jobs.artifact_dir` paths still resolve identically in Job 2; if you download the artifact onto another machine, those stored DB paths still point to `/tmp/mesh-e2e-runs/<job_id>`.
6. **Pass/fail semantics**: the workflow writes a per-claim table (command, output pattern, verdict, reason code, reported, measured runs/aggregate, delta) to `$GITHUB_STEP_SUMMARY`. `MISMATCH`, `BUILD_FAILED`, and `UNVERIFIABLE_NO_ARTIFACTS` verdicts are valid results and do **not** fail the workflow. Zero extracted claims, a missing/empty `verdicts.json`, or a crash in Stage 1/2/3 **does** fail the workflow.

## Seeded-Error Benchmark Workflow (GitHub-Hosted Ubuntu Runner)
Run the 8 generated seeded-error benchmark cases with the real Stage 2 sandbox runner via the manual workflow `.github/workflows/benchmark-eval.yml`:
1. Open **Actions → Seeded-Error Benchmark Eval → Run workflow** (`workflow_dispatch` only, `permissions: contents: read`, `persist-credentials: false`, `timeout-minutes: 45`, no secrets).
2. Builds `mesh/sandbox-py310:latest`, `mesh/sandbox-py311:latest`, `mesh/sandbox-py312:latest`, and `mesh/egress-proxy:latest` on GitHub-hosted **rootful** Docker (same rootful-vs-rootless caveat as `security-docker.yml`).
3. Generates **only the 8 mutation cases** into `/tmp/mesh-bench/{cases,repos}` using `benchmark/mutations/run_all.py`, initializes a local git repository and initial commit inside each generated repo directory (without altering any repo file, claim, tolerance, or expected verdict), and runs:
   `uv run --no-sync mesh eval --cases-dir /tmp/mesh-bench/cases --output-dir /tmp/mesh-bench/out --use-registry-runner --runner sandbox --runs-dir /tmp/mesh-bench/runs`.
4. **Static cases note**: the 6 static YAML files in `benchmark/cases/*.yaml` reference repo directories (`toy_match`, `toy_exact`, `toy_mismatch`, `toy_import_error`, `toy_missing_flag`, `toy_timeout`) that do not exist under `fixtures/repos/`. They are **self-test fixtures only** (used by `FixtureSelfTestRunner` / `nightly-eval.yml`) and are not run in `benchmark-eval.yml`.
5. **Metric notes**:
   - **Build Recovery Rate**: 2 of the 8 generated cases (`mut_04_dep_pin_removed` and `mut_05_flag_renamed`) are seeded `BUILD_FAILED`, so Build Recovery Rate can be **at most `6/8` (75.0%)** if those are judged correctly. The metric formula is unchanged.
   - **Mean Cost / Claim (USD)**: `registry_runner` mode records `cost_usd = None` and `mean_cost_usd = "n/a"` (never `0.0`). `eval_report.md` displays `cost not configured` alongside tokens used (or `tokens not recorded` when absent).
   - The summary also reports **Verdict Matches** (`n/8`) and **Reason Code Matches** (`n/8`), every metric with numerator/denominator, the 4×4 confusion matrix, and per-case expected vs. actual verdict and reason code.
6. **Artifacts & gate**: uploads `benchmark-eval-reports` (14-day retention: `eval_report.json`, `eval_report.md`, `ci_eval.log`, generated `cases/`, and `runs/` logs/verdicts) even on failure. Fails if `mesh eval` crashes, `mode != "registry_runner"` (rejects the self-test runner), `0` cases ran, or any case reports `infra_failed=True`; wrong verdicts or reason mismatches do **not** fail the job.

## Database Schema Migrations
The SQLite job store (`runs/mesh.db` by default) tracks its schema version using SQLite `PRAGMA user_version` (`CURRENT_SCHEMA_VERSION = 5` in `src/mesh/orchestrator/migrations.py`):
- **Legacy / older DBs**: before applying any pending migration, `mesh` creates a timestamped backup copy (`<stem>.backup-<YYYYMMDDTHHMMSSZ>.db`) via `sqlite3.Connection.backup()`, then applies ordered, idempotent migrations inside a transaction. Existing rows and artifact folders remain untouched.
- **Newer DBs**: if a database reports a `user_version` higher than the running code supports, `mesh` raises `SchemaVersionMismatchError` immediately without modifying or backing up the file.
- **Developer rule**: any change to `JobRecord` or `OverlayRecord` **must** increment `CURRENT_SCHEMA_VERSION` and append an ordered, idempotent migration function to `MIGRATIONS` in `src/mesh/orchestrator/migrations.py` (never rely on `SQLModel.metadata.create_all()` alone for new columns).

## Test Environment Isolation (`tests/conftest.py`)
The root `tests/conftest.py` defines an `autouse` fixture that clears all ambient `MESH_*`, `GEMINI_*`, and `GITHUB_TOKEN` environment variables for every test and restores them via `monkeypatch` afterward. Tests that require any of these variables must set them explicitly with `monkeypatch.setenv`.

> **CI caveat**: `.github/workflows/security-docker.yml` sets `MESH_REQUIRE_DOCKER=1` in the shell, and `tests/security/conftest.py` / `tests/stage2/conftest.py` read it at fixture runtime. Because the root fixture clears all `MESH_*` variables unconditionally, that CI flag will be cleared during pytest unless exempted explicitly.

## Known Limits
- **Non-arXiv PDF uploads require explicit confirmation**: non-arXiv PDFs are accepted only with `--confirm-public` (`confirm_public=true` in the API) and send paper text to a third-party LLM (`schema_version: "1.1"`, `source_kind: "pdf_upload"`).
- **CLI `--repo-url` requires `--pdf`**: `src/mesh/cli.py` rejects `--repo-url` (and `--confirm-public`) when passed with an arXiv URL instead of `--pdf`.
- **PDF source preview**: `GET /api/jobs/{job_id}/source/pdf` serves only stored uploads under `runs/<job_id>/input/` and returns `404` for arXiv URL jobs.
- **No-repo / skipped-only jobs**: when extraction emits `claims=[]` and non-empty `skipped`, the orchestrator auto-finalizes the job to `REPORTED` with `runner_kind="none"` (zero execution events) and generates a `"Reproducibility report: no code was run"` report.
- **Side file `text_statements.json`**: Stage 1 runs one experimental `LLMClient` call (`prompt_name="claim_statements"`) for verbatim quotes and title verification, persisted as `runs/<job_id>/text_statements.json` (outside frozen contracts) and rendered under `What the paper claims (stated in text, not checked)` with diagnostic reasons when empty.
- **No Gemini price table configured**: `real_stages.py` does not pass `price_table` or `max_cost` to `LLMSettings`, so the cost cap does not trigger (the token cap does).
- **Overlay pins & env overrides**: under frozen contracts v0.1, `Claim` has no fields for `dependency_pins` or `env` overrides; only validated `extra_flags` are appended to `Claim.entry.argv`. Pins and redacted env vars are recorded in `status_log.jsonl` and noted in the report `History` section (proposal in `docs/decisions.md`).
- **Draft-only issue formatter**: `format_github_issue_draft()` produces text only and never posts to GitHub.
- **No LLM in Stage 2**: enforced by `import-linter` forbidding `mesh.runner` and `mesh.judge` from importing `mesh.llm`.
- **Single-thread PDF timeout**: Python worker threads cannot forcibly kill a CPU-bound hang inside a C parser; hardened deployments should isolate PDF parsing in a subprocess/container.
