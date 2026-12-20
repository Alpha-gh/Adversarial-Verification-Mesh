# Stage 1 Claim Extractor (`mesh.ingest`, `mesh.llm`, `mesh.extractor`)

Stage 1 turns a public arXiv paper URL (or bare arXiv ID) into a validated frozen `ClaimsFile` (`schema_version: "1.0"` per `docs/decisions.md`).

> [!IMPORTANT]
> **Recall target status:** The **85% recall target has NOT been measured yet**. The three `sample_*.json` files in `benchmark/gold_claims/` are synthetic fixtures built from `tests/stage1/data/` to verify format and CLI plumbing — they are excluded from scoring by default and **do NOT demonstrate the 85% recall target**.

## Module Map
| Directory | Role |
|---|---|
| `src/mesh/ingest/` | arXiv URL/ID guard, rate-limited disk-cached fetcher (LaTeX preferred, safe archive extraction, `pdfplumber` PDF fallback), LaTeX/PDF table parsers, cell value & resolution parser, public-only GitHub privacy guard, repo link ranker, and GitHub REST API recon client. |
| `src/mesh/llm/` | Provider-neutral `LLMClient` Protocol, Google Gemini REST API client (stdlib `urllib.request`, `x-goog-api-key` header only, `temperature: 0`, `responseJsonSchema`, `jsonschema` validation), disk cache, record/replay cassettes, token & cost caps, bounded 429 retries, and versioned prompts (`src/mesh/llm/prompts/`). |
| `src/mesh/extractor/` | `ArxivClaimExtractor` (`ClaimExtractor` Protocol), narrow `LLM_PROPOSAL_SCHEMA`, capped prompt builder, pure-code deterministic validators, CLI entry point (`python -m mesh.extractor`), and cell-coordinate scorer (`python -m mesh.extractor.score`). |
| `benchmark/gold_claims/` | Per-paper gold claims JSON format, README, and 3 clearly marked sample fixtures (`"sample": true`). |
| `tests/stage1/` | Offline test suite using saved fixtures and cassettes (no network, no paid API calls). |

## Configuration & Environment Variables
| Variable | Used By | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | `mesh.llm.GeminiLLMClient` | Optional for cache/replay; required for live Gemini calls. Sent strictly in `x-goog-api-key` header, never in URL, logs, caches, cassettes, or errors. |
| `GEMINI_MODEL` | `mesh.llm.GeminiLLMClient` | Model name when `LLMSettings.model` is not set. Missing model raises `LLMConfigError` (never hardcoded). |
| `GITHUB_TOKEN` | `mesh.ingest.GitHubReconClient` | Optional. Sent strictly in `Authorization: Bearer <token>` header; redacted everywhere. |

### Key Settings
- **`LLMSettings` (`mesh.llm`):** `max_tokens` defaults to `DEFAULT_MAX_TOKENS = 100_000` (conservative active guard). Missing `price_table` entry logs a warning because cost defaults to `0.0` and cost caps cannot fire.
- **`ExtractorSettings` (`mesh.extractor`):** `schema_version="1.0"`, `max_claims=3`, `default_tolerance_value=0.005` (`abs`), `min_timeout_s=30`, `max_timeout_s=600`, `max_schema_retries=2`, `skip_gpu_claims=True`, `latex_confidence=0.9`, `pdf_confidence=0.6`, and configurable `ContextLimits`.

## Usage

### Claim Extraction CLI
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

## Security Model
- **Pre-LLM privacy guards:** Invalid, malformed, or non-arXiv inputs raise `InvalidArxivInputError` before any fetch or LLM call. Private/internal/404/missing GitHub repos return `NO_REPO` before any LLM call. Non-`github.com` hosts are rejected immediately.
- **Prompt injection defense:** `src/mesh/llm/prompts/claim_extraction_v1.txt` explicitly declares paper, table, and README text as untrusted data (never instructions). All untrusted text goes **only** in `user_prompt`, never in `systemInstruction`.
- **Narrow LLM authority:** The LLM proposes only `(table_id, row, column)`, `dataset`, `metric`, `argv`, `cwd`, `output`, and `timeout_s`. Code fills `schema_version`, `claim_id`, `reported`, `reported_resolution`, `tolerance`, `needs`, `seed`, `deterministic`, `provenance`, and `extraction_trace`.
- **Pure-code argv allowlist:** Allows only `python`/`python3 <script>`, `python`/`python3 -m <module>`, or repo-local scripts verified in `file_tree` at the pinned commit SHA. Rejects shell operators, `python -c`, `setup.py`, `python -m pip`, `ensurepip`, `venv`, `http.server`, `code`, wrapper shells, absolute paths, and `..` traversal.
- **No repo code execution:** Stage 1 never clones or executes repository code or LaTeX macros.
- **Secret redaction:** `GEMINI_API_KEY` and `GITHUB_TOKEN` are never placed in URLs, caches, cassettes, `claims.json`, `dropped.json`, `repr()`, or logs.

## Known Limitations
1. **Non-rate-limit GitHub HTTP 403:** All HTTP 403 and 429 responses from GitHub currently raise `GitHubRateLimitError` (non-rate-limit 403s such as org SAML restrictions are not yet distinguished).
2. **`extract_pdf` not implemented:** `PdfClaimExtractor.extract_pdf` is not implemented; only `ArxivClaimExtractor.extract(arxiv_url)` is provided.
3. **Real-paper cassettes & gold claims pending:** Real-paper Gemini cassettes and the 15–20 hand-annotated real gold claim files must be recorded/annotated by Member A.
4. **`pdfplumber` dependency pending:** `pdfplumber` is not yet listed in `pyproject.toml` (owned by Member C); `pdf_parser.py` imports it lazily via `importlib` so tests skip cleanly until Member C adds `pdfplumber>=0.11.0`.
