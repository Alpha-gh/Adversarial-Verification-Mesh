# Adversarial Verification Mesh (`mesh`)

`mesh` checks whether numeric results reported in tables of public research papers match what the paper's public GitHub repository outputs when run in a container sandbox. An LLM extracts candidate claims from the paper and repository metadata; sandboxed code and a plain Python judge decide the verdict.

> Developed as a three-member collaborative project with AI-assisted engineering workflows under human architectural design, code review, and verification (see [`project_context.md`](project_context.md)).

## What It Does and Does Not Do

**What it does:**
- Extracts quantitative table claims, target commands, tolerances, and output-parsing patterns from a public arXiv paper (or an uploaded PDF) and its public GitHub repository metadata into versioned JSON (`claims.json`).
- Checks out a pinned commit of the repository and executes each approved command inside a two-phase Docker sandbox (Phase A installs dependencies through an egress allowlist proxy; Phase B runs offline with a read-only root filesystem).
- Compares measured outputs against reported paper values using deterministic Python rules (no LLM in Stage 2) and writes structured verdicts (`verdicts.json`).
- Renders a constructive Reproducibility Diff report (`report.md` and `report.html`), event and trace logs, and draft GitHub issue text.
- Supports author overlay proposals (`rerun`, `approve`, `reject`) with an append-only status log so earlier verdicts are never overwritten.
- Ships with offline stubs as the default stages so anyone can run the pipeline, CLI, API, and tests from a clean clone with no API key and no Docker daemon.

**What it does not do:**
- Does not accuse authors of misconduct or infer author intent; reports phrase possible causes as hypotheses.
- Does not run an LLM inside Stage 2 (`mesh.runner` and `mesh.judge` are forbidden from importing `mesh.llm`, enforced by `import-linter`).
- Does not execute untrusted repository code on the host machine.
- Does not automatically fix missing or broken dependencies in an upstream repository (for example, adding an unlisted package to `requirements.txt`).
- Does not post issues or comments to GitHub automatically (the issue formatter produces text only).
- Does not claim real-world claim-extraction accuracy numbers yet (measured results so far cover the 8 synthetic toy-repo cases for Stage 2, plus one real paper run blocked by a missing dependency).

## How It Works: The Three Stages

The three stages communicate only through frozen, versioned JSON contracts (`src/mesh/contracts/`, exported to `contracts/schema/`):

| Stage | Purpose | LLM Allowed? | Primary Output |
| --- | --- | --- | --- |
| **Stage 1 · Extractor** | Reads paper source + public GitHub repo metadata to produce claims and skipped items. | Yes (via `mesh.llm`) | `claims.json` |
| **Stage 2 · Sandbox Runner + Judge** | Clones the pinned commit, runs Phase A (allowlisted install) and Phase B (offline execution) in Docker, parses metrics, normalizes units, applies tolerance rules, and classifies failures. | **No** (enforced by `import-linter`) | `verdicts.json` |
| **Stage 3 · Reporter** | Renders deterministic Jinja2 templates and rule-based explanations for every verdict, plus draft GitHub issue text. | No in default reporter | `report.md`, `report.html` |

Each job writes its artifacts under `runs/<job_id>/` (with job state tracked in `runs/mesh.db`):
- `claims.json` — Stage 1 output contract (`schema_version` `"1.0"` or `"1.1"`)
- `verdicts.json` — Stage 2 output contract (including skipped items mapped to `UNVERIFIABLE_NO_ARTIFACTS`)
- `report.md` and `report.html` — Stage 3 Reproducibility Diff reports
- `events.jsonl` — optional runner progress events (`phase_started`, `claim_started`, `resource_sample`, `verdict_ready`, `job_failed`)
- `trace.jsonl` — job state transitions (`QUEUED` → `EXTRACTING` → `AWAITING_APPROVAL` → `RUNNING` → `JUDGED` → `REPORTED`, or `FAILED` / `CANCELLED`)
- `status_log.jsonl` — append-only log for author overlay submissions, decisions, and reruns
- `runs/` — per-claim execution logs
- `input/` — validated uploaded PDFs (when submitted with `--pdf`)

## The Four Verdicts

Every verdict uses one of four enum values defined in [`src/mesh/contracts/enums.py`](src/mesh/contracts/enums.py), paired with a valid reason code:

| Verdict | Allowed Reason Codes | Meaning |
| --- | --- | --- |
| `MATCH_WITHIN_TOLERANCE` | `IN_BAND`, `EXACT` | Measured value matches the reported value within the configured tolerance band (after unit normalization). |
| `MISMATCH` | `OUTSIDE_BAND` | Execution succeeded and produced a parsed value outside the configured tolerance band. |
| `BUILD_FAILED` | `DEP_INSTALL_FAILED`, `IMPORT_ERROR`, `MISSING_FLAG`, `ENTRYPOINT_NOT_FOUND`, `RUNTIME_ERROR` | The repository could not be built or executed cleanly in the sandbox. |
| `UNVERIFIABLE_NO_ARTIFACTS` | `NO_REPO`, `PRIVATE_DATA`, `GPU_REQUIRED`, `TIMEOUT`, `OOM`, `METRIC_NOT_FOUND` | The claim could not be verified due to missing artifacts, resource limits, or an unparsed output metric. Not treated as a penalty. |

Skipped items reported by Stage 1 are automatically recorded as `UNVERIFIABLE_NO_ARTIFACTS` verdicts.

## Quick Start on Windows PowerShell (No API Key, Default Stubs)

### Prerequisites
- **Python 3.11** (`requires-python = ">=3.11,<3.12"` in [`pyproject.toml`](pyproject.toml))
- **[`uv`](https://docs.astral.sh/uv/)**
- Optional: **Docker** (only for `--runner sandbox` or building sandbox images)
- Optional: **Node.js and `pnpm`** (only for the `web/` frontend)

### 1. Clone and Install
```powershell
git clone https://github.com/Alpha-gh/Adversarial-Verification-Mesh.git
cd Adversarial-Verification-Mesh
uv sync --frozen
```

### 2. Run the End-to-End Pipeline on Stubs (Offline)
By default, `mesh` uses `FakeClaimExtractor`, `FakeClaimRunner`, and the real `MeshReporter`, so no API key, network access, or Docker daemon is required:

```powershell
# Run from a public arXiv URL
uv run mesh all https://arxiv.org/abs/2401.01234 --execute

# Run from the sample arXiv-stamped PDF fixture
uv run mesh all --pdf fixtures/sample_arxiv_paper.pdf --execute
```

Both commands print the artifact directory (`runs/<job_id>/`), which contains `claims.json`, `verdicts.json`, `report.md`, `report.html`, `events.jsonl`, and `trace.jsonl`.

To inspect recorded run events for a job:
```powershell
uv run mesh events <job_id>
uv run mesh events <job_id> --since-seq 2
```

### 3. Step-by-Step Pipeline & Approval Gate
Extraction always stops at `AWAITING_APPROVAL`; Stage 2 runs only with explicit approval and `--execute`:

```powershell
uv run mesh extract https://arxiv.org/abs/2401.01234
uv run mesh run <job_id> --approve --execute
uv run mesh report <job_id>
```

### 4. Author Overlays (Re-run Workflow)
Validate and submit a YAML overlay, then explicitly approve or reject it:

```powershell
uv run mesh rerun --overlay <path-to-overlay.yaml> --job <job_id>
uv run mesh approve <overlay_id>
# or reject without running Stage 2:
uv run mesh reject <overlay_id> --reason "invalid flag"
```

### 5. Evaluation Harness Self-Test (Fixture-Backed Only)
```powershell
uv run mesh eval --self-test --limit 3 --output-dir runs/eval
```
This runs the harness against a fixture table keyed by `case_id` to verify report generation and metrics wiring. It is **not** a real accuracy measurement.

### 6. Run the FastAPI Server
```powershell
uv run uvicorn mesh.api:app --host 127.0.0.1 --port 8000
```
All routes are mounted under `/api` (including `GET /api/health`, `GET /api/config`, `GET /api/jobs`, `POST /api/jobs`, `POST /api/jobs/upload`, `GET /api/jobs/{job_id}`, `GET /api/jobs/{job_id}/claims`, `GET /api/jobs/{job_id}/verdicts`, `GET /api/jobs/{job_id}/report`, `GET /api/jobs/{job_id}/events`, `GET /api/jobs/{job_id}/events/stream`, `GET /api/jobs/{job_id}/source/pdf`, `GET /api/jobs/{job_id}/source/tables`, `GET /api/jobs/{job_id}/repo/file`, `POST /api/jobs/{job_id}/approve`, `POST /api/jobs/{job_id}/cancel`, overlay endpoints, and `GET /api/benchmark`). Default CORS allows `http://localhost:5173`.

### 7. Optional: Real Stage 1 and Stage 2
Real stages are opted into via environment variables (API keys are read only from the environment and are never stored in the repo):

```powershell
# Stage 1: real extractor (requires Gemini API key and model name)
$env:MESH_EXTRACTOR = "mesh.orchestrator.real_stages:build_extractor"
$env:GEMINI_MODEL = "gemini-3.5-flash"
$env:GEMINI_API_KEY = "<your-key>"

# Stage 2: real sandbox runner (requires Docker daemon and built images)
docker build -f docker/Dockerfile.py310 -t mesh/sandbox-py310:latest docker
docker build -f docker/Dockerfile.py311 -t mesh/sandbox-py311:latest docker
docker build -f docker/Dockerfile.py312 -t mesh/sandbox-py312:latest docker
docker build -f docker/egress-proxy/Dockerfile -t mesh/egress-proxy:latest docker/egress-proxy

uv run mesh run <job_id> --approve --execute --runner sandbox
```

Stage 1 also supports offline cassette replay via `MESH_LLM_MODE=replay` and `MESH_LLM_CASSETTE=<path>`. See [`docs/runbook.md`](docs/runbook.md) for all `MESH_*` settings and PDF upload limits.

### 8. Developer Check Commands
These match CI (`.github/workflows/ci.yml`):

```powershell
uv sync --frozen
uv run ruff check .
uv run mypy src/mesh/contracts
uv run lint-imports
uv run python -m mesh.contracts.export_schema --check
uv run python scripts/export_api_schemas.py --check
uv run pytest -q
```
`pytest` deselects `docker` and `network` markers by default (`addopts = "-m 'not docker and not network'"`).

## Web UI (`web/`)

The frontend lives in `web/` (React, Vite, TypeScript, Tailwind, MSW):

```powershell
pnpm --dir web install
pnpm --dir web dev         # starts Vite dev server on http://localhost:5173
pnpm --dir web build       # type-checks and builds production bundle
pnpm --dir web lint        # runs ESLint
pnpm --dir web typecheck   # runs tsc --pretty false
pnpm --dir web test        # runs Vitest unit tests
pnpm --dir web test:e2e    # runs Playwright end-to-end tests
```

By default, `web/src/main.tsx` calls `isDemoModeEnabled()` (`VITE_DEMO_MODE !== "false"`), which starts Mock Service Worker and serves golden fixtures offline. The API client (`web/src/api/client.ts`) reads `VITE_API_BASE_URL` (default `""`).

When `VITE_DEMO_MODE=false`:
- `AppShell` switches to a `Live API` banner showing `VITE_API_BASE_URL` (or `same-origin /api`), hides `"Simulate backend down"`, and shows neutral `Sandbox · Status not reported` because `/api/health` and `/api/config` do not expose runner or sandbox state.
- Set `VITE_API_BASE_URL` to include `/api` (for example `http://127.0.0.1:8000/api`), because `apiFetchJson` calls `/jobs/...` while FastAPI mounts routes under `/api`.
- **Web approval still defaults to the stub runner** (`FakeClaimRunner`), and `POST /api/jobs/{job_id}/approve` only records approval — it does not launch Stage 2 execution.
- Before Stage 2 runs, `GET /api/jobs/{job_id}/repo/file` fetches the single requested file from `https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{path}` (no authorization header, no cross-host redirects, byte-capped) when no local checkout exists.
- `budget.llm_tokens_used` strictly mirrors `claims.json`'s `extraction_trace.tokens` (never reads the LLM cache). Because `mesh.llm.gemini` records `0` tokens on disk-cache hits, cached runs report `0` tokens.
- `JobFrame.tsx` still passes `onUseDemo` to `BackendDownState` unconditionally on error; full live browser approval into Docker sandbox execution has not been verified end to end.

## GitHub Actions Workflows

| Workflow | Trigger | What It Runs |
| --- | --- | --- |
| [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | Push (`main`, `a/**`, `b/**`, `c/**`) & PRs | `uv sync --frozen`, `ruff check .`, `mypy src/mesh/contracts`, `lint-imports`, contract JSON Schema drift check, OpenAPI/events schema drift check, offline `pytest -q`. |
| [`.github/workflows/nightly-eval.yml`](.github/workflows/nightly-eval.yml) | Nightly (`0 3 * * *`) & manual | Runs the 3-case fixture self-test (`mesh eval --self-test --limit 3`) and uploads `eval_report.json` / `eval_report.md`. |
| [`.github/workflows/security-docker.yml`](.github/workflows/security-docker.yml) | Manual (`workflow_dispatch`) | No secrets, read-only permissions, `persist-credentials: false`, 30-min timeout. Builds all four images, sets `MESH_REQUIRE_DOCKER=1`, runs `tests/security` (requires ≥ 67 collected) and `-m docker` (requires ≥ 14 collected), fails on any skip/failure/under-collection, and uploads logs and JUnit XMLs. |
| [`.github/workflows/e2e-paper.yml`](.github/workflows/e2e-paper.yml) | Manual (`workflow_dispatch`) | Read-only permissions, `persist-credentials: false`, rootful Docker in Job 2. Two-job secret isolation: Job 1 (`extract`) validates inputs (`arxiv_url` default `https://arxiv.org/abs/1902.07153`, `gemini_model` default `gemini-3.5-flash`), scopes `GEMINI_API_KEY` only to the `mesh extract` step (`uv run --no-sync`), and scans handoff files for key leakage before upload. Job 2 (`run-and-report`) has zero secrets, builds the four images, runs `mesh run --approve --execute --runner sandbox` and `mesh report`, prints a per-claim table to the job summary, and fails on zero claims, missing `verdicts.json`, or crashes (not on `MISMATCH`, `BUILD_FAILED`, or `UNVERIFIABLE_NO_ARTIFACTS`). |
| [`.github/workflows/benchmark-eval.yml`](.github/workflows/benchmark-eval.yml) | Manual (`workflow_dispatch`) | No secrets, read-only permissions, `persist-credentials: false`, 45-min timeout, rootful Docker. Builds all four images, generates the 8 mutation cases with `benchmark/mutations/run_all.py`, initializes local git repos without altering files or expectations, runs `mesh eval --use-registry-runner --runner sandbox`, uploads reports/verdicts/logs, and fails on `0` cases, self-test mode, or `infra_failed` (not on wrong verdicts). |

### How to Rerun the Three Manual Workflows
All three run on GitHub-hosted `ubuntu-latest` with **rootful Docker** (not rootless Docker):

1. **Security & Docker tests** (`security-docker.yml`, no secrets): open **Actions → Security & Docker Sandbox Tests → Run workflow**.
2. **Seeded-error benchmark** (`benchmark-eval.yml`, no secrets): open **Actions → Seeded-Error Benchmark Eval → Run workflow**. Runs only the 8 generated cases (the 6 static files in `benchmark/cases/` are self-test fixtures only).
3. **Single real paper run** (`e2e-paper.yml`, requires repository secret `GEMINI_API_KEY`): open **Actions → End-to-End Paper Verification → Run workflow**, keep or edit `arxiv_url` (default `https://arxiv.org/abs/1902.07153`) and `gemini_model` (default `gemini-3.5-flash`), and run.

## Measured Results

### Seeded-Error Benchmark (8 Synthetic Cases, Real Sandbox Runner)
This benchmark uses **small toy repos** (copied and mutated from `fixtures/repos/toy_honest/`) and **tests the sandbox runner and judge, not claim extraction**. The 6 static cases in `benchmark/cases/` are self-test fixtures only and were not used for this measurement.

| Metric | Result | Notes |
| --- | --- | --- |
| Verdict matches | `8/8` | All generated cases matched expected verdict. |
| Reason code matches | `8/8` | All generated cases matched expected reason code. |
| True Mismatch Recall | `2/2` | Expected `MISMATCH` cases detected as `MISMATCH`. |
| False Alarm Rate | `0/2` | `valid_control` cases flagged as `MISMATCH`. |
| Build Recovery | `6/8` | Maximum for this set, because `2` cases are seeded `BUILD_FAILED`. |
| Cost | `not measured` | Hardcoded to `0.0` in Stage 2-only `registry_runner` mode. |

The first run scored **`7/8`** and exposed an unenforced per-claim timeout (`claim.entry.timeout_s`); `SandboxClaimRunner` now clamps Phase B to `min(claim.entry.timeout_s, run_config.timeout_s)` (`src/mesh/runner/claim_runner.py`). No other benchmark figures are claimed.

### Real Paper Run (`arXiv 1902.07153` / `Tiiiger/SGC`)
In one real end-to-end run against arXiv **`1902.07153`** with the **`Tiiiger/SGC`** repository, all three extracted claims returned **`BUILD_FAILED` / `IMPORT_ERROR`** because the repository's requirements file does not list `torch`.

**This result says nothing about whether the paper's numbers are correct.** It only shows that the repository's declared requirements did not install `torch` inside the sandbox environment.

## Safety and Privacy

- **Sandboxed execution:** Stage 2 clones a pinned commit and runs Phase A (dependency install through an allowlisted egress proxy) separately from Phase B (offline execution with `network_mode=none` and a read-only root filesystem, unprivileged container user, dropped capabilities, memory and PID limits). Untrusted repository code is never executed on the host.
- **Rootful vs. rootless Docker caveat:** All GitHub Actions Docker runs (`security-docker.yml`, `benchmark-eval.yml`, and `e2e-paper.yml`) execute on GitHub-hosted `ubuntu-latest` with **rootful Docker** (`/var/run/docker.sock`), **not** rootless Docker (`$XDG_RUNTIME_DIR/docker.sock`).
- **No LLM in Stage 2:** `import-linter` enforces that `mesh.runner` and `mesh.judge` cannot import `mesh.llm`, directly or indirectly.
- **Command and overlay allowlists:** Commands and author overlay flags are validated against strict argv allowlists (no shell operators or host paths).
- **PDF upload guards:** Untrusted PDF uploads check `%PDF` magic bytes and enforce configurable limits (`20 MB`, `200` pages, `5.0 s` parse timeout by default). Non-arXiv PDFs require `--confirm-public` before any text is sent to an LLM.
- **Secret handling:** API keys are read only from environment variables. In `e2e-paper.yml`, `GEMINI_API_KEY` is never exposed to Job 2 (which runs untrusted repository code), inputs and job outputs are passed via `env:` rather than interpolated inside `run:`, and a pre-upload byte scan blocks artifact upload if the key appears in raw, JSON-escaped, or URL-encoded form.

## Limitations

- **Incomplete upstream dependency files:** Repositories that omit dependencies (such as `torch` in the `Tiiiger/SGC` example above) produce `BUILD_FAILED` / `IMPORT_ERROR` rather than being auto-patched.
- **GitHub runs use rootful Docker:** `security-docker.yml`, `benchmark-eval.yml`, and `e2e-paper.yml` all run on GitHub-hosted rootful Docker, not rootless Docker.
- **Benchmark scope:** The `8/8` seeded benchmark uses small toy repos and tests the sandbox runner and judge, not claim extraction; the 6 static cases in `benchmark/cases/` are self-test fixtures only (`mesh eval --self-test` is not an accuracy measurement).
- **Web approval & live API caveats:** Web approval still defaults to the stub runner (`FakeClaimRunner`), `POST /api/jobs/{job_id}/approve` records approval without launching Stage 2, the header displays `Sandbox · Status not reported` in live mode, `VITE_API_BASE_URL` must include `/api`, and `JobFrame.tsx` still passes `onUseDemo` on error. Full browser-driven approval into the Docker sandbox has not been verified end to end.
- **Cached LLM token counts:** `budget.llm_tokens_used` strictly mirrors `claims.json`'s `extraction_trace.tokens` (no cache fallback). Disk-cache hits in `mesh.llm.gemini` record `0` tokens, so cached runs display `0`.
- **PDF + `--arxiv-id` routing:** When `--pdf` is passed together with `--arxiv-id` (or the PDF has an `arXiv:` stamp on page 1), `extract_job()` currently routes via `extract(arxiv_url)` and ignores the uploaded PDF and any `--repo-url` (see [`docs/runbook.md`](docs/runbook.md)).
- **Overlay pins are not applied:** Under frozen contracts v0.1, `Claim` has no fields for `dependency_pins` or `env` overrides; only validated `extra_flags` are appended to `Claim.entry.argv`. Pins and redacted env vars are recorded in `status_log.jsonl`.
- **Single-thread PDF parse timeout:** A Python worker thread cannot forcibly terminate a CPU-bound hang inside a C PDF parser.
- **Draft-only issue formatter:** `mesh` generates draft issue text and never posts to GitHub.
- **Fixed handoff path in `e2e-paper.yml`:** Both workflow jobs use `--runs-dir /tmp/mesh-e2e-runs` so stored absolute `jobs.artifact_dir` paths inside `mesh.db` resolve identically in Job 2. If you download the artifact onto another machine, those stored DB paths still reference `/tmp/mesh-e2e-runs/<job_id>`.

## Team Roles

Ownership matches [`CODEOWNERS`](CODEOWNERS) and [`AGENTS.md`](AGENTS.md):

| Member | Contributor | Responsibility & Owned Directories |
| --- | --- | --- |
| Member A | Rishow Kunwar (`@kunwarrishow35`) | Stage 1 — Extraction, ingestion, and LLM client (`src/mesh/llm`, `src/mesh/ingest`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`). |
| Member B | [Arnab Patra (`@arnabbyte`)](https://github.com/arnabbyte) | Stage 2 — Sandbox runner, deterministic judge, dependency caching, Docker, and security tests (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`). |
| Member C | [Arghyadeep Ghosh (`@Alpha-gh`)](https://github.com/Alpha-gh) | Platform, contracts, reporter, orchestrator, evaluation harness, CLI, API, CI, and root config (`src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`, root config). |

## Further Reading

- [Runbook (`docs/runbook.md`)](docs/runbook.md) — configuration, migrations, run events, and workflow operations
- [Contracts (`docs/contracts.md`)](docs/contracts.md) — frozen v0.1 contract details and regex output rules
- [Evaluation (`docs/eval.md`)](docs/eval.md) — benchmark metrics and harness design
- [Decisions (`docs/decisions.md`)](docs/decisions.md) — recorded design decisions and proposals
- [Stage 2 guide (`docs/stage2.md`)](docs/stage2.md) · [Stage 2 contribution record](docs/contributions/arnab-patra.md) · [Stage 2 verification ledger](docs/verification/stage2-member-b.md)
- [Team and commit history (`CONTRIBUTORS.md`)](CONTRIBUTORS.md) · [Authors (`AUTHORS.md`)](AUTHORS.md) · [Project conventions (`AGENTS.md`)](AGENTS.md)
