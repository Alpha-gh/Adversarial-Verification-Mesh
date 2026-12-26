# Adversarial Verification Mesh (`mesh`)

`mesh` checks whether numeric results reported in tables of public research papers match what the paper's public GitHub repository outputs when executed in a container sandbox.

> **Important default notice:** Out of the box, `mesh` runs with **stub stages** (`FakeClaimExtractor` and `FakeClaimRunner`), which return **fake sample results** without calling any LLM, network, or Docker daemon. Real sandbox runs happen only on GitHub Actions or GitHub Codespaces with Docker (see [Use It in Your Browser](#use-it-in-your-browser) and [Safety and Privacy](#safety-and-privacy)). for the video: https://youtu.be/VZDzvXtQego 

## 1. What Mesh Is and Is Not

**What it is:**
- A deterministic checker of numeric table values in a public arXiv paper (or an uploaded PDF) against what the paper's public GitHub repository outputs when executed at a pinned commit.
- Backed by a **plain Python judge** (`src/mesh/judge/`) that parses metrics, normalizes units, applies tolerance bands, and classifies failures without any language model.
- The language model (Google Gemini, through `src/mesh/llm/`) is used **only** in Stage 1 (claim extraction and optional verbatim text-statement extraction) and Stage 3 wording helpers, never to decide a verdict.
- Wired through versioned, frozen JSON contracts (`src/mesh/contracts/`, exported to `contracts/schema/` and `contracts/openapi.json`).

**What it is not:**
- **Not an AI fact-checker** and **does not judge whether a paper is right**.
- Does not accuse authors of misconduct or infer intent; Stage 3 reports phrase possible causes as hypotheses.
- Does not execute untrusted repository code on the host machine.
- Does not silently patch upstream repositories (for example, adding unlisted packages to `requirements.txt`).
- Does not post GitHub issues or comments automatically (the formatter produces draft text only).

## 2. The Four Verdicts

Every verdict uses one of the four values defined in [`src/mesh/contracts/enums.py`](src/mesh/contracts/enums.py), paired with an allowed reason code from `VERDICT_REASON_CODES`:

| Verdict | Allowed Reason Codes | Meaning |
| --- | --- | --- |
| `MATCH_WITHIN_TOLERANCE` | `IN_BAND`, `EXACT` | Measured value matches the reported value within the configured tolerance band (after unit normalization). |
| `MISMATCH` | `OUTSIDE_BAND` | Execution succeeded and produced a parsed value outside the configured tolerance band. |
| `BUILD_FAILED` | `DEP_INSTALL_FAILED`, `IMPORT_ERROR`, `MISSING_FLAG`, `ENTRYPOINT_NOT_FOUND`, `RUNTIME_ERROR` | The repository could not be built or executed cleanly in the sandbox. |
| `UNVERIFIABLE_NO_ARTIFACTS` | `NO_REPO`, `PRIVATE_DATA`, `GPU_REQUIRED`, `TIMEOUT`, `OOM`, `METRIC_NOT_FOUND` | The claim could not be verified due to missing artifacts, resource limits, or an unparsed output metric. Skipped and not treated as a penalty. |

Stage 1 skipped items (for example, when no public repository is linked) are automatically recorded as `UNVERIFIABLE_NO_ARTIFACTS` verdicts.

## 3. The Three Stages

The three stages communicate only through frozen JSON contracts (`schema_version` `"1.0"` or `"1.1"`):

| Stage | Purpose | Where the Code Lives | LLM Allowed? | Primary Output |
| --- | --- | --- | --- | --- |
| **Stage 1 · Extractor** | Fetches/reads paper source and public GitHub metadata, extracts candidate claims and skipped items, and extracts verbatim text statements (side file). | `src/mesh/ingest/`, `src/mesh/llm/`, `src/mesh/extractor/` | Yes (via `mesh.llm`) | `claims.json`, `text_statements.json` (side file) |
| **Stage 2 · Sandbox Runner + Judge** | Clones the pinned commit, runs Phase A (allowlisted install) and Phase B (offline execution) in Docker, parses metrics, normalizes units, applies tolerance rules, and classifies failures. | `src/mesh/runner/`, `src/mesh/judge/`, `docker/` | **No** (enforced by `import-linter`) | `verdicts.json` |
| **Stage 3 · Reporter** | Renders deterministic Jinja2 templates, rule-based hypotheses, and draft GitHub issue text, plus unverified text statements. | `src/mesh/reporter/` | Wording helpers only; default reporter uses none | `report.md`, `report.html` |

Supporting platform code lives in `src/mesh/contracts/`, `src/mesh/orchestrator/`, `src/mesh/api/`, `src/mesh/eval/`, `src/mesh/cli.py`, and `web/`.

Each job stores its artifacts under `runs/<job_id>/` (job state lives in SQLite `runs/mesh.db`, schema version `5` in [`src/mesh/orchestrator/migrations.py`](src/mesh/orchestrator/migrations.py)):
- `claims.json` — Stage 1 output contract
- `text_statements.json` — side file holding verbatim quotes (or fallback/reason metadata), **not** part of the frozen contracts
- `verdicts.json` — Stage 2 output contract (including skipped items mapped to `UNVERIFIABLE_NO_ARTIFACTS`)
- `report.md` and `report.html` — Stage 3 Reproducibility Diff reports
- `events.jsonl` — runner progress events (`phase_started`, `claim_started`, `resource_sample`, `verdict_ready`, `job_failed`)
- `trace.jsonl` — job state transitions (`QUEUED`, `EXTRACTING`, `AWAITING_APPROVAL`, `RUNNING`, `JUDGED`, `REPORTED`, `FAILED`, `CANCELLED`)
- `status_log.jsonl` — append-only log for author overlay submissions, decisions, and reruns
- `runs/` — per-claim execution logs
- `input/` — validated uploaded PDFs (when submitted with `--pdf`)

## 4. Use It in Your Browser

### 4a. Demo Mode (Offline — Fake Sample Results)

**Results in demo mode are FAKE sample results, and the web UI labels them clearly as demo/mock data.** No API key, backend server, or Docker daemon is needed — Mock Service Worker serves committed fixtures inside the browser.

```powershell
pnpm --dir web install
pnpm --dir web run dev
```

Open `http://localhost:5173`. By default `VITE_DEMO_MODE` is not `"false"`, so mock mode is active automatically.

You can also run the offline CLI stub quickstart (fake stub outputs) with Python 3.11 and [`uv`](https://docs.astral.sh/uv/):

```powershell
git clone https://github.com/Alpha-gh/Adversarial-Verification-Mesh.git
cd Adversarial-Verification-Mesh
uv sync --frozen

uv run mesh all https://arxiv.org/abs/2401.01234 --execute
uv run mesh all --pdf fixtures/sample_arxiv_paper.pdf --execute
uv run mesh events <job_id>
```

### 4b. Real Mode in GitHub Codespaces

1. **Create a Codespace** from this repository (Ubuntu environment with Docker available).
2. **Install Python and web dependencies:**
   ```bash
   uv sync --frozen
   pnpm --dir web install
   ```
3. **Set environment variables in your shell** (use `read -s` so the key is never echoed, written to a file, or committed):
   ```bash
   read -s -p "GEMINI_API_KEY: " GEMINI_API_KEY; echo
   export GEMINI_API_KEY
   export GEMINI_MODEL="gemini-3.5-flash"
   export MESH_EXTRACTOR="mesh.orchestrator.real_stages:build_extractor"
   export MESH_RUNNER="sandbox"
   ```
   *(Optional: export `GITHUB_TOKEN` with `read -s` to raise GitHub REST API rate limits; it is never passed into PDF worker subprocesses or sandbox containers.)*
4. **Build the 4 sandbox images** (required before `MESH_RUNNER=sandbox` can execute claims):
   ```bash
   docker build -f docker/Dockerfile.py310 -t mesh/sandbox-py310:latest docker
   docker build -f docker/Dockerfile.py311 -t mesh/sandbox-py311:latest docker
   docker build -f docker/Dockerfile.py312 -t mesh/sandbox-py312:latest docker
   docker build -f docker/egress-proxy/Dockerfile -t mesh/egress-proxy:latest docker/egress-proxy
   ```
5. **Start the FastAPI backend** (all routes mounted under `/api`, from [`docs/runbook.md`](docs/runbook.md)):
   ```bash
   uv run uvicorn mesh.api:app --host 127.0.0.1 --port 8000
   ```
6. **In a second terminal, start the web frontend** pointed at the API (from [`docs/ui/web.md`](docs/ui/web.md)):
   ```bash
   VITE_DEMO_MODE=false VITE_API_BASE_URL="http://127.0.0.1:8000/api" pnpm --dir web run dev
   ```
   *(When using separate Codespaces forwarded ports, set `VITE_API_BASE_URL` to your forwarded port-8000 URL ending in `/api` and make sure CORS allows your forwarded frontend origin.)*
7. **Open the forwarded port for `5173`** and walk through the flow:
   1. **Check Paper (`/check`):** Upload a PDF or enter a public arXiv URL (optionally supplying a public GitHub repository URL for PDF uploads).
   2. **Confirm public:** Tick the confirmation checkbox that the paper is public.
   3. **Review (`/jobs/:jobId/review`):** Inspect extracted claims (and any undeclared dependencies detected at the pinned commit).
   4. **Approve:** Click Approve (`POST /api/jobs/{job_id}/approve` enqueues the job on a single-worker background executor).
   5. **Run (`/jobs/:jobId/run`):** Watch live SSE progress events (`GET /api/jobs/{job_id}/events/stream`, with `Last-Event-ID` replay and polling fallback).
   6. **Results (`/jobs/:jobId/results`):** Review verdicts, recorded `runner_kind` (`stub`, `sandbox`, `none`, or `unknown`), and any added dependencies.
   7. **Report (`/jobs/:jobId/report`):** View the formatted report inside a sandboxed `<iframe sandbox="" srcDoc=...>`, toggle **Formatted / Source**, download `mesh-report-<job_id>.md` or `mesh-report-<job_id>.html` (via `fetch` + `Blob`), or click **Print / Save as PDF**.

### 4c. Where Real Runs Happen & Upload Privacy

- **Real sandbox runs happen only on GitHub Actions or Codespaces with Docker** (not on developer laptops). Unless `MESH_RUNNER=sandbox` is explicitly set, both CLI and web approval default to the offline stub runner (`FakeClaimRunner`), which returns fake results.
- **PDF upload privacy:** Non-arXiv PDF uploads rely on the user's explicit public-paper confirmation (`--confirm-public` in CLI, checkbox in the web UI) and **send extracted paper text to a third-party language model (Google Gemini)**. Do **not** upload unpublished, confidential, or private manuscripts.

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

## 5. What You Get for Each Kind of Paper

- **(a) Paper with a public GitHub repository:** Stage 1 extracts runnable table-cell claims (`claims.json`) and pauses at `AWAITING_APPROVAL`. After approval, Stage 2 runs the selected claims inside Docker at the pinned commit and writes `verdicts.json`. Stage 3 generates a **Reproducibility Diff** (`report.md` and `report.html`) showing reported vs. measured vs. delta for `MATCH_WITHIN_TOLERANCE` and `MISMATCH`, concise `Reported: <value>. Not measured: <reason> (<CODE>).` lines for unmeasured claims, shared hypotheses grouped once when multiple failed claims share them, and the `What the paper claims (stated in text, not checked)` section.
- **(b) Paper with no public GitHub repository:** Jobs with `claims=[]` and non-empty `skipped` **auto-complete without approval or execution** (`runner_kind: "none"`, zero `phase_started` / `claim_started` events) and produce a **"Reproducibility report: no code was run"** report listing:
  - `Tables found (not checked)` (numeric table summaries, capped at 20; zero-numeric tables collapsed into one count note)
  - `Why nothing was checked` (neutral explanation stating no code ran, skipped items are not a penalty, and no claim is made about the paper's correctness)
  - `What the paper claims (stated in text, not checked)` (verified verbatim quotes or an explicit reason if none were extracted)

## 6. Statements in the Text (Experimental)

In addition to table-cell claims, Stage 1 makes one `LLMClient` call (`prompt_name="claim_statements"`) per paper to extract up to 12 short verbatim English quotes (with page number and `kind`: `result`, `comparison`, `contribution`, or `limitation`) and verify the paper title.

- **Strict verbatim verification:** Code keeps a quote **only** if it appears word-for-word on the stated page after normalising whitespace, ligatures, and line-end hyphenation (capped at 300 characters at a word boundary, deduplicated). Model paraphrases are dropped.
- **Shown as context only:** Reports always render the section **"What the paper claims (stated in text, not checked)"** with the closing note: *"Mesh checks table values against code and does not evaluate these sentences."* Statements are stored in the side file `runs/<job_id>/text_statements.json` (not in frozen contracts) and are **never** turned into claims or verdicts.
- **Explicit fallback and reasons:** When no statements are extracted, the report states why (`stub extractor in use`, `GEMINI_API_KEY not set`, `model call failed: <error class only>`, `budget exhausted`, `none passed verification`, or `no text`) plus a one-line diagnostic count. On LLM failure or budget exhaustion, it falls back to a deterministic pattern scan labelled `statements found by pattern scan (language model unavailable)`.
- **Experimental status:** This feature is experimental and has not been benchmarked for recall or precision.

## 7. Optional Installation of Undeclared Dependencies

Repositories sometimes omit packages they import. Before approval, `GET /api/jobs/{job_id}/missing-deps` inspects the entry script and local imports at the pinned commit via [`src/mesh/orchestrator/dep_inspector.py`](src/mesh/orchestrator/dep_inspector.py) without executing repository code:

- Excludes Python standard-library modules and local files; caps inspection at 25 files and import depth 4.
- Checks each undeclared import against a **19-package reviewed PyPI allowlist** for Python 3.10 (`REVIEWED_MISSING_DEP_ALLOWLIST`):
  `click==8.3.1`, `opencv-python-headless==4.11.0.86` (`cv2`), `python-dateutil==2.9.0.post0` (`dateutil`), `Jinja2==3.1.6` (`jinja2`), `joblib==1.5.2`, `matplotlib==3.10.7`, `networkx==3.4.2`, `numpy==2.2.6`, `packaging==25.0`, `pandas==2.3.3`, `Pillow==12.0.0` (`PIL`), `requests==2.32.5`, `scipy==1.15.3`, `six==1.17.0`, `scikit-learn==1.7.2` (`sklearn`), `sympy==1.14.0`, `threadpoolctl==3.6.0`, `tqdm==4.67.1`, `PyYAML==6.0.3` (`yaml`).
- Marks `torch`, `torchvision`, and `torchaudio` as **not installable** (`DISALLOWED_HOST_PACKAGES`) because CPU-only wheels require `download.pytorch.org`, which is not in the egress allowlist. Any unknown import is also marked not installable.
- If lookup fails (for example due to rate limiting or fetch error), the API reports `could not check` (never `nothing missing`) without blocking a normal run.
- **Opt-in only:** the Review checkbox (`install_missing_deps`) is unticked by default. When enabled, the server installs only packages from its own analysis (never package names sent by the browser), refuses to overwrite already-declared packages, installs them only inside **Phase A** of the sandbox, records `install_missing_deps`, `added_dependencies`, and `added_versions` on the job (SQLite schema v5), and includes `added_dependencies` in the dependency cache key.
- **Network and sandbox limits are unchanged:** [`docker/egress-proxy/allowlist.txt`](docker/egress-proxy/allowlist.txt) permits only 9 domains (`.pypi.org`, `.pythonhosted.org`, `.huggingface.co`, `.hf.co`, `github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`, `github-releases.githubusercontent.com`, `codeload.github.com`), and container resource/security limits are unchanged.

## 8. Evaluation

### Seeded-Error Benchmark (8 Small Synthetic Cases)
The seeded benchmark uses **8 small synthetic cases** generated by `benchmark/mutations/run_all.py` from `fixtures/repos/toy_honest/` and executed via [`.github/workflows/benchmark-eval.yml`](.github/workflows/benchmark-eval.yml). It **tests the Stage 2 sandbox runner and deterministic judge, not claim extraction**. The 6 static YAML files in `benchmark/cases/` are self-test fixtures only (`mesh eval --self-test` is not an accuracy measurement).

- **CORE-Bench and PaperBench were not run.**
- **Stage 1 claim-extraction accuracy was not measured.**

| Metric | Result | Notes |
| --- | --- | --- |
| Verdict matches | `8/8` | All generated cases matched expected verdict. |
| Reason code matches | `8/8` | All generated cases matched expected reason code. |
| True Mismatch Recall | `2/2` | Expected `MISMATCH` cases detected as `MISMATCH`. |
| False Alarm Rate | `0/2` | `valid_control` cases flagged as `MISMATCH`. |
| Build Recovery | `6/8` | Maximum possible on this set (`2` cases are seeded `BUILD_FAILED`). |
| Cost | `cost: not available (no model price configured)` | No Gemini price is configured; `registry_runner` sets `cost_usd = None` and `mean_cost_usd = "n/a"` in `src/mesh/eval/harness.py` and `.github/workflows/benchmark-eval.yml`. |

- **Commit provenance:** the initial seeded benchmark run scored `7/8` and exposed an unenforced per-claim timeout (`claim.entry.timeout_s`), fixed in commit **`262b611`** (**PR #37**).
- **Workflow run IDs:** GitHub Actions run IDs/URLs for these runs are not stored in this repository.

## 9. Real-Paper Result and Synthetic `MISMATCH` Example

- **Real paper (`arXiv 1902.07153`, `Tiiiger/SGC`):** In one real end-to-end run, all three extracted claims returned **`BUILD_FAILED` (`IMPORT_ERROR`)** because `torch` is undeclared in the repository's requirements file and is not installable under the sandbox network allowlist (`download.pytorch.org` is disallowed). This is a **correct verdict** (accurately reflecting that the repo could not be built and executed as declared), **not** a success claim and **not** evidence that the paper's numbers are right or wrong.
- **Synthetic `MISMATCH` example (`mesh-synthetic-demo`):** To exercise the `MISMATCH` path end to end, we also built a separate 1-page synthetic demo repository (`eval.py` using scikit-learn's built-in `load_digits` dataset, `seed=42`, with exact pinned Python 3.10 dependencies) containing a **planted +5.00 pp error** — Decision Tree reports `77.11%` (matches measured `0.7711`), while Gaussian Naive Bayes deliberately reports `87.89%` against measured `0.8289`. It is a repo we built for testing, not a real research paper.

## 10. Safety and Privacy

- **Default runner is a stub returning fake results:** Unless you set `MESH_RUNNER=sandbox` (or `--runner sandbox`), both CLI and web approval run `FakeClaimRunner`, which executes no repository code and returns fake fixture verdicts.
- **Where real sandbox runs happen:** Real Docker sandbox runs are executed **only on GitHub Actions or Codespaces with Docker**.
- **Rootful Docker (do not claim rootless):** All GitHub Actions Docker runs (`security-docker.yml`, `benchmark-eval.yml`, and `e2e-paper.yml`) run on GitHub-hosted `ubuntu-latest` with **rootful Docker** (`/var/run/docker.sock`).
- **What the tests prove:**
  - Offline tests verify frozen contract schemas, argv allowlists, PDF magic-byte/size/page/timeout guards, append-only overlay logs, secret redaction, HTML/Markdown `<script>` escaping, verbatim quote verification, and the `import-linter` rule forbidding `mesh.runner` and `mesh.judge` from importing `mesh.llm`.
  - Container containment tests (`tests/security`, ≥ 67 collected, and `-m docker`, ≥ 14 collected) run via `.github/workflows/security-docker.yml` inside disposable GitHub-hosted Ubuntu VMs with rootful Docker; containers run as unprivileged `USER 10001:10001` with `cap_drop=["ALL"]`, `no-new-privileges:true`, read-only rootfs in Phase B, `network_mode=none` in Phase B, and named volumes only.
- **PDF upload privacy:** Non-arXiv PDF uploads rely on the user's explicit `confirm_public` confirmation (`--confirm-public` in CLI, checkbox in the web UI) and send extracted paper text to Google Gemini. Do not upload confidential or unpublished manuscripts.
- **Secrets:** API keys (`GEMINI_API_KEY`, `GITHUB_TOKEN`) come only from environment variables, are excluded from PDF worker subprocesses and sandbox containers, and are scanned before artifact upload in `e2e-paper.yml`.

## 11. Known Limitations

- **`torch` is not installable under the egress allowlist:** CPU-only `torch` wheels require `download.pytorch.org`, which is not in `docker/egress-proxy/allowlist.txt`.
- **SGC pins `networkx==1.11`:** `Tiiiger/SGC` pins `networkx==1.11`, which fails on newer Python versions.
- **Overlay dependency pins are recorded but not applied:** Under frozen contracts v0.1, `dependency_pins` and `env` overrides in author overlays are recorded in `status_log.jsonl` only; only validated `extra_flags` are appended to `Claim.entry.argv`.
- **PDF table reading tested on few papers; image tables are not read:** Table extraction has been exercised on only a small number of PDFs; complex layouts may fail, and scanned PDFs or image-only tables without a selectable text layer cannot be read.
- **Papers with no table text yield no table values:** Papers without parseable text tables finish with `0 tables with 0 numeric values found` and only unchecked text statements (if extracted).
- **Statement extraction is experimental and checks nothing:** Verbatim quotes are context only, never create claims or verdicts, and have no measured recall/precision.
- **No Gemini model price configured:** `real_stages.py` does not pass `price_table` or `max_cost` to `LLMSettings`, so the cost cap cannot trigger (the token cap, `max_llm_tokens`, defaulting to `100,000`, does trigger).
- **CLI rejects `--repo-url` with an arXiv URL:** `src/mesh/cli.py` accepts `--repo-url` only with `--pdf`. Passing `--pdf` together with `--arxiv-id` (or an arXiv-stamped PDF) routes through `extract(arxiv_url)` and ignores the uploaded PDF and `--repo-url`.
- **Tests reading `MESH_*` variables:** Root `tests/conftest.py` clears ambient `MESH_*`, `GEMINI_*`, and `GITHUB_TOKEN` variables for every test so shell settings cannot break offline tests; note that this also clears `MESH_REQUIRE_DOCKER=1` set by `.github/workflows/security-docker.yml`.
- **PDF source preview for arXiv URL jobs:** `GET /api/jobs/{job_id}/source/pdf` serves only stored uploads under `runs/<job_id>/input/` and returns `404` for arXiv URL jobs.
- **Fixed handoff path in `e2e-paper.yml`:** Workflow jobs share `--runs-dir /tmp/mesh-e2e-runs`, so downloaded DB rows still reference `/tmp/mesh-e2e-runs/<job_id>`.
- **Draft-only issue formatter:** `mesh` generates draft issue text only and never posts to GitHub.

## 12. Credits

Ownership matches [`CODEOWNERS`](CODEOWNERS) and [`AGENTS.md`](AGENTS.md):

| Member | Contributor | Role & Owned Directories |
| --- | --- | --- |
| **Member A** | Rishow Kunwar (`@kunwarrishow35`) | Stage 1 — Paper ingestion, PDF/LaTeX parsing, and LLM claim extraction (`src/mesh/llm`, `src/mesh/ingest`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`). |
| **Member B** | [Arnab Patra (`@arnabbyte`)](https://github.com/arnabbyte) | Stage 2 — Sandbox runner, deterministic judge, dependency caching, Docker, and security tests (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`). |
| **Member C** | [Arghyadeep Ghosh (`@Alpha-gh`)](https://github.com/Alpha-gh) | Platform & Stage 3 — Contracts, reporter, orchestrator, evaluation harness, CLI, FastAPI API, CI, and root config (`src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`, root config). |

*Disclosure: This project was built with AI coding agents under human architectural design, code review, and verification.*

## GitHub Actions Workflows

| Workflow | Trigger | Summary |
| --- | --- | --- |
| [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | Push & PRs | `uv sync --frozen`, `ruff check .`, `mypy src/mesh/contracts`, `lint-imports`, contract schema check, OpenAPI/events schema check, offline `pytest -q`. |
| [`.github/workflows/nightly-eval.yml`](.github/workflows/nightly-eval.yml) | Nightly (`0 3 * * *`) & manual | Runs the 3-case fixture self-test (`mesh eval --self-test --limit 3`). |
| [`.github/workflows/security-docker.yml`](.github/workflows/security-docker.yml) | Manual (`workflow_dispatch`) | No secrets, read-only permissions, `persist-credentials: false`, 30-min timeout. Builds the 4 images, runs `tests/security` (≥ 67 collected) and `-m docker` (≥ 14 collected). |
| [`.github/workflows/e2e-paper.yml`](.github/workflows/e2e-paper.yml) | Manual (`workflow_dispatch`) | Two-job secret isolation (`GEMINI_API_KEY` scoped to Job 1 `extract` only; pre-upload key scan; Job 2 has zero secrets, builds the 4 images, runs `mesh run --approve --execute --runner sandbox` and `mesh report`). |
| [`.github/workflows/benchmark-eval.yml`](.github/workflows/benchmark-eval.yml) | Manual (`workflow_dispatch`) | No secrets, read-only permissions, `persist-credentials: false`, 45-min timeout. Builds the 4 images, generates the 8 mutation cases, and runs `mesh eval --use-registry-runner --runner sandbox`. |

## Further Reading

- [Runbook (`docs/runbook.md`)](docs/runbook.md) · [Orchestrator (`docs/orchestrator.md`)](docs/orchestrator.md) · [Contracts (`docs/contracts.md`)](docs/contracts.md)
- [Evaluation (`docs/eval.md`)](docs/eval.md) · [Reporter (`docs/reporter.md`)](docs/reporter.md) · [Author Overlays (`docs/rebuttal.md`)](docs/rebuttal.md) · [Decisions (`docs/decisions.md`)](docs/decisions.md)
- [Stage 1 guide (`docs/stage1.md`)](docs/stage1.md) · [Stage 2 guide (`docs/stage2.md`)](docs/stage2.md) · [Stage 2 contribution record](docs/contributions/arnab-patra.md) · [Stage 2 verification ledger](docs/verification/stage2-member-b.md)
- [Authors (`AUTHORS.md`)](AUTHORS.md) · [Contributors (`CONTRIBUTORS.md`)](CONTRIBUTORS.md) · [Project conventions (`AGENTS.md`)](AGENTS.md)
