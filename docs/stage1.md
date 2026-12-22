# Stage 1 Claim Extractor (`mesh.ingest`, `mesh.llm`, `mesh.extractor`)

Stage 1 turns either a public arXiv paper URL (or bare arXiv ID) into a validated frozen `ClaimsFile` (`schema_version: "1.0"` per `docs/decisions.md`), or an uploaded PDF file into a validated `ClaimsFile` (`schema_version: "1.1"`, `source_kind: "pdf_upload"`, implementing `PdfClaimExtractor.extract_pdf`).

> [!IMPORTANT]
> **Recall target status:** The **85% recall target has NOT been measured yet**. The three `sample_*.json` files in `benchmark/gold_claims/` are synthetic fixtures built from `tests/stage1/data/` to verify format and CLI plumbing — they are excluded from scoring by default and **do NOT demonstrate the 85% recall target**.

## Module Map
| Directory | Role |
|---|---|
| `src/mesh/ingest/` | arXiv URL/ID guard, rate-limited disk-cached fetcher (LaTeX preferred, safe archive extraction, `pdfplumber` PDF fallback), uploaded-PDF guard + isolated clean-env subprocess parser (`pdf_guard.py`, `_pdf_worker.py`), LaTeX/PDF table parsers, cell value & resolution parser, public-only GitHub privacy guard, repo link ranker, and GitHub REST API recon client. |
| `src/mesh/llm/` | Provider-neutral `LLMClient` Protocol, Google Gemini REST API client (stdlib `urllib.request`, `x-goog-api-key` header only, `temperature: 0`, `responseJsonSchema`, `jsonschema` validation), disk cache with `delete_cached_responses_for_hash`, record/replay cassettes, token & cost caps, bounded 429 retries, and versioned prompts (`src/mesh/llm/prompts/`). |
| `src/mesh/extractor/` | `ArxivClaimExtractor` implementing both `ClaimExtractor.extract(arxiv_url)` (`v1.0`) and `PdfClaimExtractor.extract_pdf(pdf_path, repo_url=..., source_sha256=...)` (`v1.1`), narrow `LLM_PROPOSAL_SCHEMA`, capped prompt builder, pure-code deterministic validators, CLI entry point (`python -m mesh.extractor`), and cell-coordinate scorer (`python -m mesh.extractor.score`). |
| `benchmark/gold_claims/` | Per-paper gold claims JSON format, README, and 3 clearly marked sample fixtures (`"sample": true`). |
| `tests/stage1/` | Offline test suite using synthetic saved fixtures and cassettes (no network, no paid API calls). |

## Configuration & Environment Variables
| Variable | Used By | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | `mesh.llm.GeminiLLMClient` | Optional for cache/replay; required for live Gemini calls. Sent strictly in `x-goog-api-key` header, never in URL, logs, caches, cassettes, or errors. Never inherited by the PDF parsing child process. |
| `GEMINI_MODEL` | `mesh.llm.GeminiLLMClient` | Model name when `LLMSettings.model` is not set. Missing model raises `LLMConfigError` (never hardcoded). |
| `GITHUB_TOKEN` | `mesh.ingest.GitHubReconClient` | Optional. Sent strictly in `Authorization: Bearer <token>` header; redacted everywhere. Never inherited by the PDF parsing child process. |

### Key Settings
- **`LLMSettings` (`mesh.llm`):** `max_tokens` defaults to `DEFAULT_MAX_TOKENS = 100_000` (conservative active guard). Missing `price_table` entry logs a warning because cost defaults to `0.0` and cost caps cannot fire.
- **`ExtractorSettings` (`mesh.extractor`):** `schema_version="1.0"` (arXiv), `pdf_schema_version="1.1"` (uploaded PDF), `max_claims=3`, `default_tolerance_value=0.005` (`abs`), `min_timeout_s=30`, `max_timeout_s=600`, `max_schema_retries=2`, `skip_gpu_claims=True`, `latex_confidence=0.9`, `pdf_confidence=0.6`, configurable `ContextLimits`, and `PdfGuardSettings`.
- **`PdfGuardSettings` (`mesh.ingest`):** `max_bytes=20 MiB`, `max_pages=200`, `parse_timeout_s=15.0`, `max_memory_mb=512`, `min_text_chars=1`, `max_title_length=200`.

## Usage

### arXiv Claim Extraction CLI
```bash
# Live run (requires GEMINI_API_KEY and GEMINI_MODEL)
uv run python -m mesh.extractor https://arxiv.org/abs/2401.01234v2 \
  --output runs/demo/claims.json \
  --max-tokens 100000 \
  --max-claims 3

# Offline replay run using a recorded cassette
uv run python -m mesh.extractor 2401.01234v2 \
  --output runs/demo/claims.json \
  --mode replay \
  --cassette path/to/cassette.json \
  --model gemini-test-model
```
Writes `claims.json` (validated `ClaimsFile`) and a sibling `dropped.json` containing every dropped/rejected proposal and over-limit claim with its reason (`dropped.json` is not part of `ClaimsFile`).

### Uploaded PDF Extraction (`PdfClaimExtractor.extract_pdf`)
```python
from pathlib import Path
from mesh.extractor import ArxivClaimExtractor

claims_file = extractor.extract_pdf(
    Path("paper.pdf"),
    repo_url="https://github.com/owner/repo",  # optional; otherwise ranked from PDF text
    source_sha256=None,  # optional; verified against computed SHA-256 if supplied
)
```
- Produces `ClaimsFile` with `schema_version="1.1"`, `paper.source_kind="pdf_upload"`, `paper.arxiv_id=None`, `paper.source_sha256=<64-hex>`, and claim IDs shaped `pdf:<sha256[:12]>#<table>.r<row>.c<col>`.
- To remove all cached LLM responses for a specific uploaded PDF hash:
  ```python
  from mesh.llm import delete_cached_responses_for_hash

  removed = delete_cached_responses_for_hash(cache_dir, sha256_digest)
  ```
  `source_hash` is stored as cache metadata only and is **not** mixed into `prompt_hash`.

### Gold Claims Scorer CLI
```bash
# Score real gold papers only (default: skips "sample": true)
uv run python -m mesh.extractor.score <claims_dir> benchmark/gold_claims

# Include the 3 sample fixtures (smoke test only)
uv run python -m mesh.extractor.score <claims_dir> benchmark/gold_claims --include-samples

# Exit non-zero if any ungrounded claim is detected
uv run python -m mesh.extractor.score <claims_dir> benchmark/gold_claims --strict-ungrounded
```
Matches extracted and gold claims strictly by right-anchored `(table, row, column)` coordinate parsed from `claim_id` (supporting dots, colons, and underscores in table labels). Prints explicit denominators next to every metric. Any gold paper with no extracted claims file counts as zero recall and is explicitly listed as `MISSING CLAIMS`.

## Recording & Replaying Cassettes
1. **Record mode (`--mode record --cassette <path>`):** Exact execution order is:
   1. Check disk cache (if hit, return cached answer; no live call).
   2. Check token & cost budget caps.
   3. Call Gemini REST endpoint (`POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`).
   4. Validate response (candidates present, not safety-blocked, not `MAX_TOKENS`, valid JSON, matches caller JSON Schema).
   5. Save to disk cache and record entry in the cassette file (no API keys or auth headers stored).
2. **Replay mode (`--mode replay --cassette <path>`):** Checks disk cache, then cassette only. Missing entries fail loudly with `CassetteMissError` and never touch the network.

> [!CAUTION]
> **Never commit cassettes or caches recorded from real uploaded papers.** They may contain proprietary or sensitive paper text. Keep all committed test fixtures synthetic.

## Security Model
- **Pre-LLM privacy guards:** Invalid, malformed, or non-arXiv inputs raise `InvalidArxivInputError` before any fetch or LLM call. Explicit `repo_url` passed to `extract_pdf` is validated by `parse_github_repo_url` before any parsing or LLM call. Private/internal/404/missing GitHub repos return `NO_REPO` with zero LLM calls.
- **Uploaded PDF isolation:** Checks regular-file/no-symlink path, bounded byte cap (`20 MiB`), `%PDF` magic bytes (ignores `.pdf` extension), SHA-256 verification, page cap (`200`), encrypted rejection, and scanned/no-text-layer rejection (`PdfScannedError`). Parsing (`pypdf` + `pdfplumber`) runs inside an isolated child process (`mesh.ingest._pdf_worker`) with:
  - **Clean allowlisted environment:** no `GEMINI_API_KEY`, `GITHUB_TOKEN`, or arbitrary secrets inherited.
  - **Timeout:** killed on expiration (`PdfParseTimeoutError`).
  - **Memory cap:** POSIX `resource.setrlimit(RLIMIT_AS, ...)`; Windows Job Object (`JOB_OBJECT_LIMIT_PROCESS_MEMORY`) via stdlib `ctypes` (if a restricted Windows host prevents attaching a Job Object, a warning is recorded and timeout + size + page caps remain active).
- **Title sanitization:** Control characters stripped, whitespace collapsed, length capped (`200` chars). Used only for display in `PaperInfo.title`, never in `systemInstruction`.
- **No paper text logging:** Uploaded PDF text and metadata titles are never logged.
- **Prompt injection defense:** `src/mesh/llm/prompts/claim_extraction_v1.txt` explicitly declares paper, table, and README text as untrusted data (never instructions). All untrusted text goes **only** in `user_prompt`, never in `systemInstruction`.
- **Narrow LLM authority & argv allowlist:** The LLM proposes only `(table_id, row, column)`, `dataset`, `metric`, `argv`, `cwd`, `output`, and `timeout_s`. Code fills `schema_version`, `claim_id`, `reported`, `reported_resolution`, `tolerance`, `needs`, `seed`, `deterministic`, `provenance`, and `extraction_trace`. `validate_argv_allowlist` blocks shell operators, `python -c`, `setup.py`, `python -m pip`, `ensurepip`, `venv`, `http.server`, `code`, wrapper shells, absolute paths, and `..` traversal.
- **Secret redaction:** `GEMINI_API_KEY` and `GITHUB_TOKEN` are never placed in URLs, caches, cassettes, `claims.json`, `dropped.json`, `repr()`, or logs.

## Known Limitations
1. **Non-rate-limit GitHub HTTP 403:** All HTTP 403 and 429 responses from GitHub currently raise `GitHubRateLimitError` (non-rate-limit 403s such as org SAML restrictions are not yet distinguished).
2. **Real-paper cassettes & gold claims pending:** Real-paper Gemini cassettes and the 15–20 hand-annotated real gold claim files must be recorded/annotated by Member A.
3. **Scanned PDFs (no OCR):** Uploaded PDFs without a selectable text layer are rejected with `PdfScannedError`; OCR is out of scope for Stage 1.
4. **Windows Job Object caveat:** On hosts where Windows disallows nested Job Object assignment, process memory cannot be OS-capped inside the child; timeout, size, and page caps still apply and a warning is attached to `InspectedPdf.warnings`.
5. **`pyproject.toml` dependency note:** `pdfplumber` (`0.11.11`) is installed in the local environment and tested without skipping; confirm Member C has `pdfplumber>=0.11.0` committed in `pyproject.toml` if not yet merged on `main`.

## Contract Fields to Request from Member C (Not Modified Here)
- `PaperInfo.page_count: int | None` and `PaperInfo.filename: str | None` (sanitized basename only) for audit/UI display.
- `PaperRef.page: int | None` (1-indexed PDF page number for clickable UI provenance).
- `ClaimsFile.warnings: list[str]` (or `ExtractionTrace.warnings`) to surface non-fatal PDF extraction warnings.
- `ExtractionTrace.source_kind: PaperSourceKind | None` (to distinguish LaTeX vs. PDF extraction telemetry).
