# Deterministic Claim-to-Code Reproducibility Mesh (`mesh`)

`mesh` is a narrow, benchmarked, sandboxed tool that checks whether numeric results reported in tables of public arXiv ML/CS papers match what the paper's public GitHub repository actually outputs when run.
It is not an AI fact-checker and does not judge scientific truth: a plain Python assertion engine, never an LLM, decides each verdict.
The pipeline has three stages that communicate only through versioned JSON contracts (`schema_version: "1.0"`): Stage 1 extracts grounded claims (`claims.json`), Stage 2 runs commands in rootless Docker and judges outputs (`verdicts.json`), and Stage 3 renders a constructive Reproducibility Diff draft without accusing authors of anything.
Execution is opt-in (`--execute`), budgeted per job, and restricted to public arXiv papers and public GitHub repositories.

## Documentation

- [docs/stage1.md](docs/stage1.md) — technical guide
- [docs/stage1_contribution.md](docs/stage1_contribution.md) — contribution record with commits
- [docs/stage1_verification.md](docs/stage1_verification.md) — checks and live-test log
- [project_context.md](project_context.md) — shared project context and locked decisions

## Contributors

| Member | Name | GitHub | Stage | Summary |
|---|---|---|---|---|
| Member A | Rishow Kunwar | [`@kunwarrishow35`](https://github.com/kunwarrishow35) | Stage 1 | Claim extraction, ingestion, Gemini LLM layer, uploaded-PDF support, and scoring |
| Member B | Arnab Patra | [`@arnabbyte`](https://github.com/arnabbyte) | Stage 2 | Two-phase rootless Docker sandbox runner, deterministic judge, security suite, and mutations |
| Member C | Arghyadeep Ghosh | [`@Alpha-gh`](https://github.com/Alpha-gh) | Platform & Integration | Contracts, reporter, orchestrator, evaluation harness, CLI, API, and root config |

## Team

| Member | Name | GitHub | Role |
|---|---|---|---|
| Member A | Rishow Kunwar | [`@kunwarrishow35`](https://github.com/kunwarrishow35) | Stage 1: Claim Extraction & LLM (`src/mesh/ingest`, `src/mesh/llm`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`) |
| Member B | Arnab Patra | [`@arnabbyte`](https://github.com/arnabbyte) | Stage 2: Sandbox Runner & Judge (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`) |
| Member C | Arghyadeep Ghosh | [`@Alpha-gh`](https://github.com/Alpha-gh) | Platform, Contracts, Reporting, Evaluation & Integration (`src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`, root config) |

## Stage 1 contribution (Member A)

### Scope

- **Owned Stage 1 directories:** `src/mesh/ingest`, `src/mesh/llm`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`, and `docs/stage1.md`.
- **Git author identity:** Rishow Kunwar ([`@kunwarrishow35`](https://github.com/kunwarrishow35)).
- **Excluded from totals:** merge commits and other team members' commits.

Stage 1 (`a/stage1`, 6 non-merge feature commits, 66 distinct files, `+11,458 / -96`) turns a public arXiv URL/ID (`schema_version: "1.0"`) or an uploaded PDF (`schema_version: "1.1"`) plus its public GitHub repository into a validated `ClaimsFile` JSON contract. Full technical details are in [docs/stage1.md](docs/stage1.md) and [docs/stage1_contribution.md](docs/stage1_contribution.md).

### Feature commits on `a/stage1`

| Hash | Date | Subject |
|---|---|---|
| `f889b85` | 2026-12-20 | `feat(ingest): add arXiv fetcher, LaTeX table parser, and PDF fallback` |
| `3ff7722` | 2026-12-20 | `feat(ingest): add GitHub privacy guard, repo link finder, and recon` |
| `f7f5c1d` | 2026-12-20 | `feat(llm): add Gemini LLMClient with caching, cassettes, and budgets` |
| `ef26d42` | 2026-12-20 | `feat(extractor): add Stage 1 ArxivClaimExtractor, validators, and CLI` |
| `c330f49` | 2026-12-20 | `feat(stage1): add gold claims, scorer, adversarial/privacy tests, and docs` |
| `c9334f0` | 2026-12-20 | `feat(stage1): add extract_pdf implementing PdfClaimExtractor v1.1` |

Later commits on the branch are documentation commits: `74068de`, `52eaaf8`, and `89e56b9`.

### Files and lines changed per Stage 1 directory

| Directory / File | Distinct Files | Insertions | Deletions |
|---|---:|---:|---:|
| `src/mesh/ingest` | 12 | +3,739 | -3 |
| `src/mesh/llm` | 7 | +1,039 | -1 |
| `src/mesh/extractor` | 6 | +2,253 | -71 |
| `tests/stage1` | 36 | +3,970 | -5 |
| `benchmark/gold_claims` | 4 | +326 | -0 |
| `docs/stage1.md` | 1 | +131 | -16 |
| **Total** | **66** | **+11,458** | **-96** |

### Module map

| Module | Purpose | Key Behaviours |
|---|---|---|
| `src/mesh/ingest` | Paper & repo ingestion | arXiv URL/ID input guard; rate-limited disk-cached fetcher (3 s live interval); safe LaTeX archive extraction; LaTeX table parser (`\multicolumn`, `\multirow`, `\textbf`, `\pm`, `%`, citations, comments) with cell-level provenance and decimal resolution detection; `pdfplumber` PDF fallback (`pdfplumber` added by Member C); uploaded-PDF guard (`pdf_guard.py`) with isolated clean-env child process (`_pdf_worker.py`); public-only GitHub privacy guard, repo link ranker, and GitHub REST API recon client (commit SHA pinning, bounded requirement-file fetch, distinct `GitHubRateLimitError` on 403/429). |
| `src/mesh/llm` | Provider-neutral LLM layer | `LLMClient` protocol + Google Gemini REST implementation (`urllib.request`, `temperature: 0`, `responseJsonSchema`, `jsonschema` validation); model from `LLMSettings`/`GEMINI_MODEL` (never hardcoded); `GEMINI_API_KEY` sent strictly via `x-goog-api-key` header; disk cache keyed by prompt hash and model; `delete_cached_responses_for_hash` for uploaded PDFs; record/replay cassettes; an active token cap (`DEFAULT_MAX_TOKENS = 100_000`) and an optional cost cap that only applies to models with a configured price; bounded 429 retries; versioned prompt files (`src/mesh/llm/prompts/`). |
| `src/mesh/extractor` | Claim extraction & scoring | `ArxivClaimExtractor` implementing both `ClaimExtractor.extract` (`v1.0`) and `PdfClaimExtractor.extract_pdf` (`v1.1`); narrow `LLM_PROPOSAL_SCHEMA` and capped context builder; pure-code deterministic validators (grounding, repo-file existence, `argv` allowlist, timeout clamping to 600 s, evidence-based `seed`/`deterministic` and `needs.gpu`/`needs.artifacts`); dedupe, ranking, `claims.json` + sibling `dropped.json` CLI (`python -m mesh.extractor`); right-anchored `(table, row, column)` gold-claims scorer (`python -m mesh.extractor.score`). |
| `benchmark/gold_claims` | Gold claims format & fixtures | Format README and 3 clearly marked synthetic sample fixtures (`"sample": true`, excluded from scoring by default). |
| `tests/stage1` | Offline test suite | 191 collected offline tests using saved fixtures and cassettes (no network, no paid API calls), including adversarial prompt-injection tests, privacy/key-redaction tests, PDF guard tests, and JSON Schema conformance tests. |

### Security design

- **Pre-LLM privacy guards:** Non-arXiv inputs, malformed URLs, and private/non-GitHub repos are rejected before any LLM call. Repo-less papers return `NO_REPO` with zero LLM calls.
- **Secret isolation:** `GEMINI_API_KEY` and `GITHUB_TOKEN` are sent only in request headers, never in URLs, logs, caches, cassettes, `claims.json`, `dropped.json`, or `repr()`.
- **Untrusted input separation:** Paper, table, and README text are treated strictly as untrusted data and placed only in `user_prompt`, never in `systemInstruction` (`claim_extraction_v1.txt`).
- **Uploaded PDF isolation:** Checks regular file (no symlink), size cap (`20 MiB`), `%PDF` magic bytes, optional SHA-256 verification, page cap (`200`), encrypted rejection, and scanned/no-text-layer rejection (`PdfScannedError`). Parsing runs in a child process with a clean allowlisted environment (no API keys or tokens), timeout kill, and OS memory cap (POSIX `RLIMIT_AS`; Windows Job Object via `ctypes` with warning fallback).
- **Command allowlist & code authority:** The LLM proposes only cell coordinates, dataset/metric labels, `argv`, `cwd`, `output`, and `timeout_s`. Code fills `schema_version`, `claim_id`, `reported`, `reported_resolution`, `tolerance`, `needs`, `seed`, `deterministic`, `provenance`, and `extraction_trace`. Shell operators, `python -c`, `setup.py`, `python -m pip`, `ensurepip`, `venv`, `http.server`, `code`, absolute paths, and `..` traversal are rejected.

### Design decisions and live-test findings

- **Design decisions & plan amendments:** Separated HTTP 403/429 (`GitHubRateLimitError`) and 401 (`GitHubAuthError`) from `NO_REPO`; kept printed percent values in ingest and normalized to `0`–`1` in the extractor; required a conservative active token cap by default (`DEFAULT_MAX_TOKENS`), warnings when a model has no price-table entry, and treating empty candidates, safety blocks, and `MAX_TOKENS` as `InvalidLLMOutputError`; required evidence-backed `deterministic`/`seed`, 600 s timeout clamp, sibling `dropped.json`, `"sample": true` exclusion in the scorer, and right-anchored `claim_id` parsing; required clean-env child-process PDF parsing, title sanitization, and cache deletion by file hash.
- **Live testing & defects found (`arXiv:1704.04960v1`, pinned commit `ded40b5b319fe13e8eb40147113e9fced53433ed`):**
  - *(Critical)* The LLM emitted reported numbers themselves as regex patterns (`"0.9914"`, `"0.8279"`, `"0.9378"`) with no capture group and unescaped `.`, making `MISMATCH` detection impossible; `validate_output_spec()` only checked `re.compile()`.
  - *(High)* All three target scripts (`src/table_1_mnist.py`, `src/table_1_cifar10.py`, `src/table_1_svhn.py`) print `loss: {0:.4f} acc: {1:.4f}` four times each (`model0` clean/adv, `model1` clean/adv) and train from scratch with legacy TF 1.x / Keras 1.x APIs.
  - *(Medium)* Enclosing `\multicolumn` parent header `f_1` was dropped from `column_label` (`"(X_test)"`).
  - *(Medium)* `paper.source_kind` serialized as `null` for arXiv papers instead of `"arxiv"` (`PaperSourceKind.ARXIV`).
  - *(Windows test)* `tests/stage1/test_fetcher.py::test_fetch_latex_caches_and_rate_limits` fails on Windows due to CRLF vs. LF line-ending normalization.

### Known limitations

1. **85% recall target not measured:** The 85% Stage 1 recall target has **not** been measured yet.
2. **Real gold claims not yet annotated:** Only 3 synthetic fixture files (`"sample": true`) exist under `benchmark/gold_claims/`; they verify format and scorer CLI plumbing only and are excluded from scoring by default.
3. **Windows CRLF/LF test failure (re-verified 2026-12-22):** `tests/stage1/test_fetcher.py::test_fetch_latex_caches_and_rate_limits` still fails on Windows (`1 failed in 1.80s`; full suite `1 failed, 288 passed, 1 warning in 22.89s`) because `sample_paper.tex` is read with `\r\n` from the git working tree while reading back from the disk cache normalizes line endings to `\n`.
4. **Live-run extractor defects awaiting follow-up fix:** Circular `output.pattern` acceptance in `validate_output_spec()`, multi-print ambiguity in script stdout, missing `\multicolumn` parent header in `column_label`, and `paper.source_kind=null` for arXiv papers (see [docs/stage1_verification.md](docs/stage1_verification.md)).
5. **Open items carried from [docs/stage1.md](docs/stage1.md):**
   - All GitHub HTTP 403 and 429 responses currently raise `GitHubRateLimitError` (non-rate-limit 403s such as org SAML restrictions are not yet distinguished).
   - Real-paper Gemini cassettes and the 15–20 hand-annotated gold claim files are still pending.
   - Scanned PDFs (no selectable text layer) are rejected with `PdfScannedError`; OCR is out of scope.
   - On Windows hosts where nested Job Object assignment is disallowed, child-process memory cannot be OS-capped; timeout, size, and page caps remain active.

### Also by Member A: web UI

Member A also built the web UI (`web/`, merged into `main`), comprising 8 non-merge commits touching `web/` on `main`.

## Stage 2 contribution (Member B)

- **Author:** Arnab Patra ([`@arnabbyte`](https://github.com/arnabbyte))
- **Role:** Stage 2: Sandbox Runner and Judge
- **Owned directories:** `src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`
- **Core components:**
  - Safe repository checkout at a pinned commit.
  - Environment detection from dependency files.
  - Two-phase rootless Docker sandbox: Phase A installs dependencies through an allow-list proxy; Phase B runs with no network, a read-only filesystem, dropped capabilities, non-root user, and CPU, memory, and process limits.
  - Deterministic judge with output parsers, unit normalisation, a tolerance engine, and a signed delta.
  - `SandboxClaimRunner` with a failure classifier and a live event stream.
  - Security suite of 10 hostile test repositories.
  - Deterministic benchmark mutations with expected verdicts.
  - Docker SDK compatibility hardening.
  - VM verification automation in `docker/vm/mesh-vm.sh` *(file not present on branch `a/stage1`, not linked)*.
- **Test counts:** to be confirmed by Member B.
- **Known limitation:** Phase A installation through the proxy is not covered by the current Docker tests.

## Platform, contracts & integration (Member C)

- **Author:** Arghyadeep Ghosh ([`@Alpha-gh`](https://github.com/Alpha-gh))
- **Role:** Platform, Contracts, Reporting, Evaluation & Integration
- **Owned directories:** `src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`, root config

Details to be added by Member C.
