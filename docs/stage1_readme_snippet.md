## Team

| Member | Name | GitHub | Role |
|---|---|---|---|
| Member A | Rishow Kunwar | [`@kunwarrishow35`](https://github.com/kunwarrishow35) | Stage 1: Claim Extraction & LLM (`src/mesh/ingest`, `src/mesh/llm`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`) |
| Member B | Arnab Patra | [`@arnabbyte`](https://github.com/arnabbyte) | Stage 2: Sandbox Runner & Judge (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`) |
| Member C | Arghyadeep Ghosh | [`@Alpha-gh`](https://github.com/Alpha-gh) | Platform, Contracts, Reporting, Evaluation & Integration (`src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`, root config) |

## Stage 1 Contribution Summary (Member A)

Stage 1 (`a/stage1`, 6 non-merge commits, 66 files) turns a public arXiv URL/ID (`schema_version: "1.0"`) or an uploaded PDF (`schema_version: "1.1"`) plus its public GitHub repository into a validated `ClaimsFile` JSON contract.
It includes a rate-limited, disk-cached arXiv fetcher with safe archive extraction, LaTeX and `pdfplumber` table parsers with cell-level provenance and decimal resolution detection, and a public-only GitHub privacy guard, repo link ranker, and commit-pinned recon client.
Uploaded PDFs pass magic-byte, size, page, encryption, SHA-256, and scanned-text guards and are parsed inside an isolated clean-environment child process with no inherited API keys or tokens.
LLM access goes exclusively through `mesh.llm`'s `LLMClient` interface and Gemini REST client (`x-goog-api-key` header only, `temperature: 0`, JSON Schema validation, disk cache, record/replay cassettes, an active token cap and an optional cost cap that only applies to models with a configured price, and bounded 429 retries).
`ArxivClaimExtractor` uses pure-code deterministic validators for cell grounding, repo-file existence, `argv` allowlisting, timeout clamping, and evidence-based `seed`/`deterministic`/`needs` fields, writing `claims.json` and sibling `dropped.json`.
A gold-claims format, 3 marked synthetic sample fixtures, a right-anchored `(table, row, column)` scorer, and 191 collected offline tests (including adversarial prompt-injection and privacy tests) live under `benchmark/gold_claims/` and `tests/stage1/`.
Built with Google Antigravity under Rishow Kunwar's direction (design decisions, plan reviews, live testing on `arXiv:1704.04960`, and defect triage).

- Technical docs: [docs/stage1.md](docs/stage1.md)
- Contribution record & git evidence: [docs/stage1_contribution.md](docs/stage1_contribution.md)
- Verification & live test log: [docs/stage1_verification.md](docs/stage1_verification.md)

### Also by Member A: web UI

Member A also built the web UI (`web/`, merged into `main`) with Google Antigravity under Rishow Kunwar's direction, comprising 8 non-merge commits touching `web/` on `main`.
