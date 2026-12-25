# Adversarial Verification Mesh (`mesh`)

`mesh` checks whether numeric results reported in tables of public research papers match what the paper's public GitHub repository outputs when executed in a container sandbox.

> **Important default notice:** Out of the box, `mesh` runs with **stub stages** (`FakeClaimExtractor` and `FakeClaimRunner`), which return **fake fixture results** without calling any LLM, network, or Docker daemon. Real sandbox runs happen only on GitHub Actions or Codespaces when opted into explicitly (see [How to Run](#how-to-run) and [Safety and Privacy](#safety-and-privacy)).

## What It Is and Is Not

**What it is:**
- A reproducibility checker that extracts candidate claims from a public arXiv paper (or an uploaded PDF) and its public GitHub repository metadata, runs approved commands in a container sandbox at a pinned commit, and compares measured outputs against reported paper numbers.
- Backed by a **deterministic Python judge** (`mesh.judge`) that parses metrics, normalizes units, applies tolerance bands, and classifies failures without any LLM.
- Wired through versioned, frozen JSON contracts (`src/mesh/contracts/`, exported to `contracts/schema/` and `contracts/openapi.json`).

**What it is not:**
- **Not an AI fact-checker:** Stage 2 (`mesh.runner` and `mesh.judge`) uses zero LLM calls (enforced by `import-linter`).
- Does not accuse authors of misconduct or infer intent; Stage 3 reports phrase possible causes as hypotheses.
- Does not execute untrusted repository code on the host machine.
- Does not silently patch upstream repositories (for example, adding unlisted packages to `requirements.txt`).
- Does not post GitHub issues or comments automatically (the formatter produces draft text only).
- Does not report real-world claim-extraction accuracy numbers: the seeded benchmark covers 8 small synthetic toy-repo cases for Stage 2, and CORE-Bench and PaperBench were not run.

## The Four Verdicts

Every verdict uses one of four values defined in [`src/mesh/contracts/enums.py`](src/mesh/contracts/enums.py), paired with an allowed reason code:

| Verdict | Allowed Reason Codes | Meaning |
| --- | --- | --- |
| `MATCH_WITHIN_TOLERANCE` | `IN_BAND`, `EXACT` | Measured value matches the reported value within the configured tolerance band (after unit normalization). |
| `MISMATCH` | `OUTSIDE_BAND` | Execution succeeded and produced a parsed value outside the configured tolerance band. |
| `BUILD_FAILED` | `DEP_INSTALL_FAILED`, `IMPORT_ERROR`, `MISSING_FLAG`, `ENTRYPOINT_NOT_FOUND`, `RUNTIME_ERROR` | The repository could not be built or executed cleanly in the sandbox. |
| `UNVERIFIABLE_NO_ARTIFACTS` | `NO_REPO`, `PRIVATE_DATA`, `GPU_REQUIRED`, `TIMEOUT`, `OOM`, `METRIC_NOT_FOUND` | The claim could not be verified due to missing artifacts, resource limits, or an unparsed output metric. Not treated as a penalty. |

Skipped items reported by Stage 1 are automatically recorded as `UNVERIFIABLE_NO_ARTIFACTS` verdicts.

## The Three Stages

The three stages communicate only through frozen JSON contracts (`schema_version` `"1.0"` or `"1.1"`):

| Stage | Purpose | LLM Allowed? | Primary Output |
| --- | --- | --- | --- |
| **Stage 1 · Extractor** | Reads paper source + public GitHub repo metadata to emit claims and skipped items. | Yes (via `mesh.llm`) | `claims.json` |
| **Stage 2 · Sandbox Runner + Judge** | Clones the pinned commit, runs Phase A (allowlisted install) and Phase B (offline execution) in Docker, parses metrics, normalizes units, applies tolerance rules, and classifies failures. | **No** (enforced by `import-linter`) | `verdicts.json` |
| **Stage 3 · Reporter** | Renders deterministic Jinja2 templates and rule-based hypotheses for every verdict, plus draft GitHub issue text. | No in default reporter | `report.md`, `report.html` |

Each job stores its artifacts under `runs/<job_id>/` (job state lives in SQLite `runs/mesh.db`, schema version `5` in `src/mesh/orchestrator/migrations.py`):
- `claims.json` — Stage 1 output contract
- `verdicts.json` — Stage 2 output contract (including skipped items mapped to `UNVERIFIABLE_NO_ARTIFACTS`)
- `report.md` and `report.html` — Stage 3 Reproducibility Diff reports
- `events.jsonl` — optional runner progress events (`phase_started`, `claim_started`, `resource_sample`, `verdict_ready`, `job_failed`)
- `trace.jsonl` — job state transitions (`QUEUED`, `EXTRACTING`, `AWAITING_APPROVAL`, `RUNNING`, `JUDGED`, `REPORTED`, `FAILED`, `CANCELLED`)
- `status_log.jsonl` — append-only log for author overlay submissions, decisions, and reruns
- `runs/` — per-claim execution logs
- `input/` — validated uploaded PDFs (when submitted with `--pdf`)

## How to Run

### Prerequisites
- **Python 3.11** (`requires-python = ">=3.11,<3.12"` in [`pyproject.toml`](pyproject.toml))
- **[`uv`](https://docs.astral.sh/uv/)**
- Optional: **Docker** (only for real sandbox runs on GitHub Actions or Codespaces)
- Optional: **Node.js and `pnpm`** (only for the `web/` frontend)

### Clean-Clone Quickstart (Offline Default Stubs — Fake Results)
Default stages are `mesh.orchestrator.stubs:FakeClaimExtractor`, `mesh.orchestrator.stubs:FakeClaimRunner`, and `mesh.reporter:MeshReporter`. No API key, network access, or Docker daemon is needed, and the verdicts produced are **fake stub outputs** for exercising the pipeline:

```powershell
git clone https://github.com/Alpha-gh/Adversarial-Verification-Mesh.git
cd Adversarial-Verification-Mesh
uv sync --frozen

# End-to-end stub run from a public arXiv URL
uv run mesh all https://arxiv.org/abs/2401.01234 --execute

# End-to-end stub run from the sample arXiv-stamped PDF fixture
uv run mesh all --pdf fixtures/sample_arxiv_paper.pdf --execute

# Inspect recorded events for a job
uv run mesh events <job_id>
uv run mesh events <job_id> --since-seq 2
```

### Step-by-Step Pipeline, Overlays, Evaluation, and API
Extraction stops at `AWAITING_APPROVAL`; Stage 2 runs only with explicit approval and `--execute`:

```powershell
# Extract -> approve & run -> report
uv run mesh extract https://arxiv.org/abs/2401.01234
uv run mesh run <job_id> --approve --execute
uv run mesh report <job_id>

# Submit, approve, or reject an author overlay YAML (append-only status log)
uv run mesh rerun --overlay <path-to-overlay.yaml> --job <job_id>
uv run mesh approve <overlay_id>
uv run mesh reject <overlay_id> --reason "invalid flag"

# Fixture-backed harness self-test (NOT a real accuracy measurement)
uv run mesh eval --self-test --limit 3 --output-dir runs/eval

# Start the FastAPI server (all routes mounted under /api)
uv run uvicorn mesh.api:app --host 127.0.0.1 --port 8000
```

### Environment Variables (Names Only — Never Commit Values)
| Variable | Purpose | Default / Notes |
| --- | --- | --- |
| `MESH_EXTRACTOR` | Stage 1 extractor import spec or alias (`stub`, `real`) | Default: `mesh.orchestrator.stubs:FakeClaimExtractor`. Use `mesh.orchestrator.real_stages:build_extractor` (or `real`) for live/replay extraction. |
| `MESH_RUNNER` | Stage 2 runner import spec or alias (`stub`, `sandbox`, `real`) | Default: `mesh.orchestrator.stubs:FakeClaimRunner` (**fake results**). Use `sandbox` (or `mesh.runner:SandboxClaimRunner`) for Docker execution. |
| `GEMINI_API_KEY` | Gemini API key read by `mesh.llm.GeminiLLMClient` | Required only for live/record Stage 1 extraction (not needed for stubs or replay). |
| `GEMINI_MODEL` | Gemini model name for Stage 1 extraction | Required when using `real_stages:build_extractor` (no hardcoded default in `GeminiLLMClient`). |
| `GITHUB_TOKEN` | Optional GitHub token for `mesh.ingest.GitHubReconClient` | Raises GitHub REST API rate limits; never passed into PDF worker subprocesses or sandbox containers. |

Offline Stage 1 replay uses `MESH_LLM_MODE=replay` and `MESH_LLM_CASSETTE`. Additional `MESH_*` settings are documented in [`docs/runbook.md`](docs/runbook.md).

### Developer Checks (Matching `.github/workflows/ci.yml`)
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

## Web Run Flow (`web/`)

Run the frontend locally with:

```powershell
pnpm --dir web install
pnpm --dir web dev         # Vite dev server on http://localhost:5173
pnpm --dir web lint
pnpm --dir web typecheck
pnpm --dir web test
pnpm --dir web build
pnpm --dir web test:e2e
```

By default, `VITE_DEMO_MODE` is enabled (`VITE_DEMO_MODE !== "false"`), so Mock Service Worker serves committed fixtures offline. Set `VITE_DEMO_MODE=false` and `VITE_API_BASE_URL=http://127.0.0.1:8000/api` (including `/api`) to talk to the FastAPI backend.

The live API exposes 22 HTTP operations across 20 paths under `/api` (matching [`contracts/openapi.json`](contracts/openapi.json)), and `GET /api/config` reports `runner_kind`, `runner_available`, and `runner_detail`. The header badge shows `Runner · Stub (not real)`, `Runner · Sandbox ready`, or `Runner · Sandbox unavailable` (falling back to `Sandbox · Status not reported` only when `runner_kind` is missing). `JobFrame.tsx` guards `onUseDemo` behind `isDemoModeEnabled()`.

The five stages of the web run flow are:
1. **Approve (`/jobs/:jobId/review`):** Selects claims and optionally checks missing-dependency installation (unticked by default). `POST /api/jobs/{job_id}/approve` persists the selected claims and enqueues the job on a single-worker background executor (`auto_run_on_approve = True` in `src/mesh/api/app.py`).
2. **Run (`/jobs/:jobId/run`):** Streams progress events over SSE (`GET /api/jobs/{job_id}/events/stream`, with `Last-Event-ID` replay) and falls back to polling `GET /api/jobs/{job_id}/events?since_seq=...`.
3. **Results (`/jobs/:jobId/results`):** Displays verdicts returned by `GET /api/jobs/{job_id}/verdicts` alongside the recorded `runner_kind` (`stub`, `sandbox`, or `unknown` for legacy jobs) and any `added_dependencies`.
4. **Report (`/jobs/:jobId/report`):** Renders `GET /api/jobs/{job_id}/report`, generated only when the job reaches `JUDGED`.
5. **Replies (`/jobs/:jobId/results` drawer & `/overlays`):** Submits, approves, or rejects YAML overlays (`POST /api/jobs/{job_id}/overlays`, `POST /api/overlays/{overlay_id}/approve`, `POST /api/overlays/{overlay_id}/reject`) with an append-only `status_log.jsonl`. Earlier verdicts are never overwritten.

The default runner for web approval is still the stub runner (`FakeClaimRunner`), unless the server is started with `MESH_RUNNER=sandbox`.

## Opt-In Installation of Undeclared Dependencies

Repositories sometimes omit packages they import. Before approval, `GET /api/jobs/{job_id}/missing-deps` inspects the entry script and local imports at the pinned commit via `src/mesh/orchestrator/dep_inspector.py` without executing repository code:

- Excludes Python standard-library modules and local files; caps inspection at 25 files and import depth 4.
- Checks each undeclared import against a **19-package reviewed PyPI allowlist** for Python 3.10 (`REVIEWED_MISSING_DEP_ALLOWLIST` in `src/mesh/orchestrator/dep_inspector.py`):
  `click==8.3.1`, `opencv-python-headless==4.11.0.86` (`cv2`), `python-dateutil==2.9.0.post0` (`dateutil`), `Jinja2==3.1.6` (`jinja2`), `joblib==1.5.2`, `matplotlib==3.10.7`, `networkx==3.4.2`, `numpy==2.2.6`, `packaging==25.0`, `pandas==2.3.3`, `Pillow==12.0.0` (`PIL`), `requests==2.32.5`, `scipy==1.15.3`, `six==1.17.0`, `scikit-learn==1.7.2` (`sklearn`), `sympy==1.14.0`, `threadpoolctl==3.6.0`, `tqdm==4.67.1`, `PyYAML==6.0.3` (`yaml`).
- Marks `torch`, `torchvision`, and `torchaudio` as **not installable** (`DISALLOWED_HOST_PACKAGES`) because CPU-only wheels require `download.pytorch.org`, which is not in the egress allowlist. Any unknown import is also marked not installable.
- If lookup fails (for example due to rate limiting or fetch error), the API reports an error status (`could not check` rather than `nothing missing`) without blocking a normal run.
- **Opt-in only:** the Review checkbox (`install_missing_deps`) is unticked by default. When enabled, the server installs only packages from its own analysis (never package names sent by the browser), refuses to overwrite already-declared packages, installs them only inside **Phase A** of the sandbox, records `install_missing_deps`, `added_dependencies`, and `added_versions` on the job (SQLite schema v5), and includes `added_dependencies` in the dependency cache key so cached environments stay separate.
- **Network and sandbox limits are unchanged:** [`docker/egress-proxy/allowlist.txt`](docker/egress-proxy/allowlist.txt) still permits only the 9 domains (`.pypi.org`, `.pythonhosted.org`, `.huggingface.co`, `.hf.co`, `github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`, `github-releases.githubusercontent.com`, `codeload.github.com`), and container resource/security limits are unchanged.

## Evaluation

### Seeded-Error Benchmark (8 Small Synthetic Cases)
The seeded benchmark uses **8 small synthetic cases** generated by `benchmark/mutations/run_all.py` from `fixtures/repos/toy_honest/` and executed via `.github/workflows/benchmark-eval.yml`. It **tests the Stage 2 sandbox runner and deterministic judge, not claim extraction**. The 6 static YAML files in `benchmark/cases/` are self-test fixtures only (`mesh eval --self-test` is not an accuracy measurement).

**CORE-Bench and PaperBench were not run.**

| Metric | Result | Notes |
| --- | --- | --- |
| Verdict matches | `8/8` | All generated cases matched expected verdict. |
| Reason code matches | `8/8` | All generated cases matched expected reason code. |
| True Mismatch Recall | `2/2` | Expected `MISMATCH` cases detected as `MISMATCH`. |
| False Alarm Rate | `0/2` | `valid_control` cases flagged as `MISMATCH`. |
| Build Recovery | `6/8` | Maximum possible on this set (`2` cases are seeded `BUILD_FAILED`). |
| Cost | `cost: not available (no model price configured)` | No Gemini model price is configured; `registry_runner` sets `cost_usd = None` and `mean_cost_usd = "n/a"` in `src/mesh/eval/harness.py` (`.github/workflows/benchmark-eval.yml` summary text still mentions `cost_usd = 0.0`). |

- **Commit provenance:** the initial seeded benchmark run scored `7/8` and exposed an unenforced per-claim timeout (`claim.entry.timeout_s`), fixed in commit **`262b611`** (**PR #37**, merged as `d812bf1`).
- **Workflow run IDs:** GitHub Actions run IDs/URLs for the `7/8` and `8/8` runs are **not stored in this repository** and are intentionally not invented here.

## Real-Paper Run (`arXiv 1902.07153` / `Tiiiger/SGC`)

In one real end-to-end run against **`arXiv 1902.07153`** with the **`Tiiiger/SGC`** repository, all three extracted claims returned **`BUILD_FAILED` (`IMPORT_ERROR`)** because `torch` is undeclared in the repository's requirements file and is not installable under the sandbox network allowlist (`download.pytorch.org` is disallowed).

This is reported as a **correct verdict** (accurately reflecting that the repository could not be built and executed in the sandbox as declared), **not** as a success claim and **not** as evidence that the paper's reported numbers are right or wrong.

*(The GitHub Actions run ID for this run is not stored in the repository.)*

## GitHub Actions Workflows

| Workflow | Trigger | Summary |
| --- | --- | --- |
| [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | Push & PRs | `uv sync --frozen`, `ruff check .`, `mypy src/mesh/contracts`, `lint-imports`, contract schema check, OpenAPI/events schema check, offline `pytest -q`. |
| [`.github/workflows/nightly-eval.yml`](.github/workflows/nightly-eval.yml) | Nightly (`0 3 * * *`) & manual | Runs the 3-case fixture self-test (`mesh eval --self-test --limit 3`). |
| [`.github/workflows/security-docker.yml`](.github/workflows/security-docker.yml) | Manual (`workflow_dispatch`) | No secrets, read-only permissions, `persist-credentials: false`, 30-min timeout. Builds the 4 images, sets `MESH_REQUIRE_DOCKER=1`, runs `tests/security` (requires ≥ 67 collected) and `-m docker` (requires ≥ 14 collected). |
| [`.github/workflows/e2e-paper.yml`](.github/workflows/e2e-paper.yml) | Manual (`workflow_dispatch`) | Two-job secret isolation (`GEMINI_API_KEY` scoped to Job 1 `extract` only; pre-upload key scan; Job 2 has zero secrets, builds the 4 images, runs `mesh run --approve --execute --runner sandbox` and `mesh report`). |
| [`.github/workflows/benchmark-eval.yml`](.github/workflows/benchmark-eval.yml) | Manual (`workflow_dispatch`) | No secrets, read-only permissions, `persist-credentials: false`, 45-min timeout. Builds the 4 images, generates the 8 mutation cases, and runs `mesh eval --use-registry-runner --runner sandbox`. |

## Safety and Privacy

- **Default runner is a stub returning fake results:** Unless you explicitly configure `MESH_RUNNER=sandbox` (or `--runner sandbox`), both CLI and web approval run `FakeClaimRunner`, which executes no repository code and returns fake fixture verdicts.
- **Where real sandbox runs happen:** Real Docker sandbox runs are executed **only on GitHub Actions or Codespaces**, not on developer laptops.
- **Rootful Docker caveat (do not claim rootless):** All GitHub Actions Docker runs (`security-docker.yml`, `benchmark-eval.yml`, and `e2e-paper.yml`) run on GitHub-hosted `ubuntu-latest` with **rootful Docker** (`/var/run/docker.sock`), **not** rootless Docker.
- **What the tests prove:** Offline tests verify contract schemas, argv allowlists, PDF magic-byte/size/page/timeout guards, append-only overlay logs, secret redaction, and the `import-linter` rule forbidding `mesh.runner` and `mesh.judge` from importing `mesh.llm`. Container containment tests (`tests/security` and `-m docker`) run on rootful GitHub-hosted Ubuntu runners inside disposable VMs; containers run as unprivileged `USER 10001:10001` with `cap_drop=["ALL"]`, `no-new-privileges:true`, read-only rootfs in Phase B, `network_mode=none` in Phase B, and named volumes only.
- **PDF upload privacy:** Non-arXiv PDF uploads rely on the user's explicit `confirm_public` confirmation (`--confirm-public` in CLI, checkbox in the web UI) and send extracted paper text to a third-party language model (Google Gemini). Do not upload confidential or private manuscripts.
- **Secrets:** API keys (`GEMINI_API_KEY`, `GITHUB_TOKEN`) come only from environment variables. In `e2e-paper.yml`, `GEMINI_API_KEY` is never exposed to Job 2 and a pre-upload byte scan checks handoff artifacts for key leakage.

## Known Limitations

- **`torch` is not installable and SGC pins `networkx==1.11`:** CPU-only `torch` wheels require `download.pytorch.org`, which is not in the sandbox allowlist. In addition, `Tiiiger/SGC` pins `networkx==1.11`, which fails on newer Python versions.
- **Overlay dependency pins are not applied:** Under frozen contracts v0.1, `dependency_pins` and `env` overrides in author overlays are recorded in `status_log.jsonl` only; only validated `extra_flags` are appended to `Claim.entry.argv`.
- **PDF table reading has limited testing:** PDF table extraction has been tried on only a few files and may miss or misread complex layouts; scanned PDFs without a text layer are rejected.
- **PDF source preview failed on a real run:** `GET /api/jobs/{job_id}/source/pdf` serves only stored uploads under `runs/<job_id>/input/` and returns `404` for jobs without a stored PDF (such as arXiv URL jobs).
- **Run tab showed no CPU or memory samples on real runs:** Real sandbox runs did not display CPU/memory samples in the Run tab when `resource_sample` events were absent.
- **No Gemini model price configured:** `src/mesh/orchestrator/real_stages.py` does not pass a `price_table` or `max_cost` to `LLMSettings`, so the cost cap does not trigger (the token cap, `max_llm_tokens` defaulting to `100,000`, does trigger). Disk-cache hits in `mesh.llm.gemini` also record `0` tokens.
- **CLI rejects `--repo-url` with an arXiv URL:** `src/mesh/cli.py` rejects `--repo-url` unless `--pdf` is passed (`--repo-url` works with `--pdf`). In addition, when `--pdf` is passed with `--arxiv-id` (or an arXiv-stamped PDF), `extract_job()` routes through `extract(arxiv_url)` and ignores the uploaded PDF and any `--repo-url`.
- **Shell `MESH_*` variables can affect tests:** Some tests historically failed if `MESH_*` variables were set in the shell. Root `tests/conftest.py` (PR #46) now clears ambient `MESH_*`, `GEMINI_*`, and `GITHUB_TOKEN` variables for every test; note that this also clears `MESH_REQUIRE_DOCKER=1` set by `.github/workflows/security-docker.yml` unless exempted in a follow-up.
- **Single-thread PDF timeout in orchestrator intake:** A Python worker thread cannot forcibly terminate a CPU-bound hang inside a C PDF parser (`settings.py` defaults to `5.0 s`; Stage 1's isolated subprocess worker guard `PdfGuardSettings` defaults to `15.0 s`).
- **Draft-only issue formatter:** `mesh` generates draft issue text only and never posts to GitHub.
- **Fixed handoff path in `e2e-paper.yml`:** Workflow jobs share `--runs-dir /tmp/mesh-e2e-runs`, so downloaded DB rows still reference `/tmp/mesh-e2e-runs/<job_id>`.

## Credits

Ownership matches [`CODEOWNERS`](CODEOWNERS) and [`AGENTS.md`](AGENTS.md):

| Member | Contributor | Role & Owned Directories |
| --- | --- | --- |
| **Member A** | Rishow Kunwar (`@kunwarrishow35`) | Stage 1 — Paper ingestion, PDF/LaTeX parsing, and LLM claim extraction (`src/mesh/llm`, `src/mesh/ingest`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`). |
| **Member B** | [Arnab Patra (`@arnabbyte`)](https://github.com/arnabbyte) | Stage 2 — Sandbox runner, deterministic judge, dependency caching, Docker, and security tests (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`). |
| **Member C** | [Arghyadeep Ghosh (`@Alpha-gh`)](https://github.com/Alpha-gh) | Platform & Stage 3 — Contracts, reporter, orchestrator, evaluation harness, CLI, FastAPI API, CI, and root config (`src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`, root config). |

*Disclosure: This project was built with AI coding agents under human architectural design, code review, and verification.*

## Further Reading

- [Runbook (`docs/runbook.md`)](docs/runbook.md) — configuration, migrations (schema v5), run events, and workflow operations
- [Orchestrator (`docs/orchestrator.md`)](docs/orchestrator.md) — state machine, CLI, FastAPI `/api` routes, and artifacts
- [Contracts (`docs/contracts.md`)](docs/contracts.md) — frozen v0.1 contract details and regex output rules
- [Evaluation (`docs/eval.md`)](docs/eval.md) — benchmark metrics and unconfigured cost reporting
- [Decisions (`docs/decisions.md`)](docs/decisions.md) — recorded design decisions and proposals
- [Author Overlays (`docs/rebuttal.md`)](docs/rebuttal.md) · [Reporter (`docs/reporter.md`)](docs/reporter.md)
- [Stage 1 guide (`docs/stage1.md`)](docs/stage1.md) · [Stage 2 guide (`docs/stage2.md`)](docs/stage2.md) · [Stage 2 contribution record](docs/contributions/arnab-patra.md) · [Stage 2 verification ledger](docs/verification/stage2-member-b.md)
- [Authors (`AUTHORS.md`)](AUTHORS.md) · [Contributors (`CONTRIBUTORS.md`)](CONTRIBUTORS.md) · [Project conventions (`AGENTS.md`)](AGENTS.md)
