# Stage 1 Contribution Record — Rishow Kunwar (`@kunwarrishow35`)

## Scope
This document is an evidence-based record of Member A's **Stage 1 Claim Extractor** contribution on branch `a/stage1`, derived directly from git history and repository files.

- **Owned Stage 1 directories:** `src/mesh/ingest`, `src/mesh/llm`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`, and `docs/stage1.md`.
- **Git author identity:** Rishow Kunwar ([`@kunwarrishow35`](https://github.com/kunwarrishow35)).
- **Excluded from totals:** merge commits and other team members' commits.
- **UI work:** My UI work is documented separately in `docs/ui_contribution.md` on branch `ui/web`.

## Development Method (AI-Assisted)
All Stage 1 implementation code, tests, and documentation were built with an AI coding agent (**Google Antigravity**) under my direction. I do not claim to have hand-written the code. My direct human role covered:
- Making architectural and contract-consumption decisions (for example: stdlib `urllib` over adding SDKs, strict `x-goog-api-key` header placement, keeping `NO_REPO` separate from HTTP 403/429 rate-limit errors, and keeping `schema_version="1.0"` for arXiv vs. `"1.1"` for uploaded PDFs).
- Reviewing and amending every implementation plan before edits were made.
- Running offline checks and live end-to-end tests using my own Gemini API key.
- Inspecting real-paper outputs against the source LaTeX and pinned GitHub scripts, and finding and triaging defects.

## Commits on `a/stage1` (Non-Merge, Member A Only)

| Hash | Date | Subject |
|---|---|---|
| `f889b85` | 2026-12-20 | `feat(ingest): add arXiv fetcher, LaTeX table parser, and PDF fallback` |
| `3ff7722` | 2026-12-20 | `feat(ingest): add GitHub privacy guard, repo link finder, and recon` |
| `f7f5c1d` | 2026-12-20 | `feat(llm): add Gemini LLMClient with caching, cassettes, and budgets` |
| `ef26d42` | 2026-12-20 | `feat(extractor): add Stage 1 ArxivClaimExtractor, validators, and CLI` |
| `c330f49` | 2026-12-20 | `feat(stage1): add gold claims, scorer, adversarial/privacy tests, and docs` |
| `c9334f0` | 2026-12-20 | `feat(stage1): add extract_pdf implementing PdfClaimExtractor v1.1` |

*Total:* **6 non-merge commits** on `a/stage1`.

## Files and Lines Changed per Stage 1 Directory

Computed from `git log --no-merges --numstat` filtered to Rishow Kunwar's commits on `a/stage1`:

| Directory / File | Distinct Files | Insertions | Deletions |
|---|---:|---:|---:|
| `src/mesh/ingest` | 12 | +3,739 | -3 |
| `src/mesh/llm` | 7 | +1,039 | -1 |
| `src/mesh/extractor` | 6 | +2,253 | -71 |
| `tests/stage1` | 36 | +3,970 | -5 |
| `benchmark/gold_claims` | 4 | +326 | -0 |
| `docs/stage1.md` | 1 | +131 | -16 |
| **Total** | **66** | **+11,458** | **-96** |

## Module Map

| Module | Purpose | Key Behaviours |
|---|---|---|
| `src/mesh/ingest` | Paper & repo ingestion | arXiv URL/ID input guard (rejects non-arXiv and malformed input before fetch); rate-limited disk-cached fetcher (3 s live interval); safe LaTeX archive extraction; LaTeX table parser (`\multicolumn`, `\multirow`, `\textbf`, `\pm`, `%`, citations, comments) with cell-level provenance and decimal resolution detection; `pdfplumber` PDF fallback (flagged lower confidence); uploaded-PDF guard (`pdf_guard.py`) with isolated clean-env child process (`_pdf_worker.py`); public-only GitHub privacy guard, repo link ranker, and GitHub REST API recon client (commit SHA pinning, bounded requirement-file fetch, distinct `GitHubRateLimitError` on 403/429). |
| `src/mesh/llm` | Provider-neutral LLM layer | `LLMClient` protocol + Google Gemini REST implementation (`urllib.request`, `temperature: 0`, `responseJsonSchema`, `jsonschema` validation); model from `LLMSettings`/`GEMINI_MODEL` (never hardcoded); `GEMINI_API_KEY` sent strictly via `x-goog-api-key` header; disk cache keyed by prompt hash and model; `delete_cached_responses_for_hash` for uploaded PDFs; record/replay cassettes; an active token cap (`DEFAULT_MAX_TOKENS = 100_000`) and an optional cost cap that only applies to models with a configured price; bounded 429 retries; versioned prompt files (`src/mesh/llm/prompts/`). |
| `src/mesh/extractor` | Claim extraction & scoring | `ArxivClaimExtractor` implementing both `ClaimExtractor.extract` (`v1.0`) and `PdfClaimExtractor.extract_pdf` (`v1.1`); narrow `LLM_PROPOSAL_SCHEMA` and capped context builder; pure-code deterministic validators (grounding, repo-file existence, `argv` allowlist, timeout clamping to 600 s, evidence-based `seed`/`deterministic` and `needs.gpu`/`needs.artifacts`); dedupe, ranking, `claims.json` + sibling `dropped.json` CLI (`python -m mesh.extractor`); right-anchored `(table, row, column)` gold-claims scorer (`python -m mesh.extractor.score`). |
| `benchmark/gold_claims` | Gold claims format & fixtures | Format README and 3 clearly marked synthetic sample fixtures (`"sample": true`, excluded from scoring by default). |
| `tests/stage1` | Offline test suite | 191 collected offline tests using saved fixtures and cassettes (no network, no paid API calls), including adversarial prompt-injection tests, privacy/key-redaction tests, PDF guard tests, and JSON Schema conformance tests. |

## Security Design
- **Pre-LLM privacy guards:** Non-arXiv inputs, malformed URLs, and private/non-GitHub repos are rejected before any LLM call. Repo-less papers return `NO_REPO` with zero LLM calls.
- **Secret isolation:** `GEMINI_API_KEY` and `GITHUB_TOKEN` are sent only in request headers, never in URLs, logs, caches, cassettes, `claims.json`, `dropped.json`, or `repr()`.
- **Untrusted input separation:** Paper, table, and README text are treated strictly as untrusted data and placed only in `user_prompt`, never in `systemInstruction` (`claim_extraction_v1.txt`).
- **Uploaded PDF isolation:** Checks regular file (no symlink), size cap (`20 MiB`), `%PDF` magic bytes, optional SHA-256 verification, page cap (`200`), encrypted rejection, and scanned/no-text-layer rejection (`PdfScannedError`). Parsing runs in a child process with a clean allowlisted environment (no API keys or tokens), timeout kill, and OS memory cap (POSIX `RLIMIT_AS`; Windows Job Object via `ctypes` with warning fallback).
- **Command allowlist & code authority:** The LLM proposes only cell coordinates, dataset/metric labels, `argv`, `cwd`, `output`, and `timeout_s`. Code fills `schema_version`, `claim_id`, `reported`, `reported_resolution`, `tolerance`, `needs`, `seed`, `deterministic`, `provenance`, and `extraction_trace`. Shell operators, `python -c`, `setup.py`, `python -m pip`, `ensurepip`, `venv`, `http.server`, `code`, absolute paths, and `..` traversal are rejected.

## Human Contributions (Decisions, Plan Reviews & Live Defect Triage)
- **Design decisions & plan amendments:**
  - Separated HTTP 403/429 (`GitHubRateLimitError`) and 401 (`GitHubAuthError`) from `NO_REPO` (only 404/private/internal repos map to `NO_REPO`).
  - Kept printed percent values in ingest (`91.2%` -> `91.2`, `is_percent=True`) and normalized to `0`–`1` in the extractor (`0.912`).
  - Required a conservative active token cap by default (`DEFAULT_MAX_TOKENS`), warnings when a model has no price-table entry, and treating empty candidates, safety blocks, and `MAX_TOKENS` as `InvalidLLMOutputError`.
  - Required `deterministic=True` and `seed` to be backed by `argv`/README evidence rather than trusting the LLM; clamped `timeout_s` to 600 s; added sibling `dropped.json`; added `"sample": true` exclusion by default in the scorer; required right-anchored `claim_id` parsing for labels containing dots or colons.
  - Required clean-env child process for uploaded-PDF parsing, title sanitization, explicit cache deletion by file hash, and honest Windows Job Object caveats in `docs/stage1.md`.
- **Live testing & defect findings (`arXiv:1704.04960v1`):**
  - Ran the Stage 1 extractor live with my own Gemini API key and manually verified the 3 extracted claims against `tbl:accuracy-summary` in the cached LaTeX source and the pinned GitHub commit (`ded40b5b319fe13e8eb40147113e9fced53433ed`).
  - **Defect found (Critical):** The LLM emitted the reported numbers themselves as regex patterns (`"0.9914"`, `"0.8279"`, `"0.9378"`), with no capture group and unescaped `.` — making `MISMATCH` detection impossible. `validate_output_spec()` only checked `re.compile()`.
  - **Defect found (High):** All three target scripts (`src/table_1_mnist.py`, `src/table_1_cifar10.py`, `src/table_1_svhn.py`) print `loss: {0:.4f} acc: {1:.4f}` four times each (`model0` clean/adv, `model1` clean/adv), making label-less regexes ambiguous, and train from scratch with legacy TF 1.x / Keras 1.x APIs.
  - **Defect found (Medium):** The enclosing `\multicolumn` parent header `f_1` was dropped from `column_label` (`"(X_test)"`), leaving `f_1` vs. `f_2` ambiguous.
  - **Defect found (Medium):** `paper.source_kind` serialized as `null` for arXiv papers instead of `"arxiv"` (`PaperSourceKind.ARXIV`).
  - **Defect found (Windows test):** `tests/stage1/test_fetcher.py::test_fetch_latex_caches_and_rate_limits` fails on Windows due to CRLF vs. LF line-ending normalization.

## Evidence (Verifier Commands)
Run from the repository root on branch `a/stage1`:

```text
git branch --show-current
git log --no-merges --author="Rishow Kunwar" --oneline a/stage1
git log --no-merges --author="Rishow Kunwar" --numstat --pretty=format:"" a/stage1
git shortlog -sne --no-merges a/stage1
uv run pytest tests/stage1 --collect-only -q
```

See [stage1_verification.md](stage1_verification.md) for current check results and the live test log, and [stage1.md](stage1.md) for technical documentation.
