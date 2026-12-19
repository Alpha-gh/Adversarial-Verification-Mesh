# Architecture Decisions

## Proposal: Supporting Non-arXiv Papers (Status: Proposed, Not Implemented)

Currently, `mesh` accepts only public arXiv papers (`https://arxiv.org/abs/<id>` or `/pdf/<id>`, or uploaded PDFs carrying an arXiv identifier stamp / validated `--arxiv-id` override). Supporting non-arXiv papers (e.g., conference proceedings PDFs, OpenReview, bioRxiv, or private/internal manuscripts) requires contract and policy changes that are **not** implemented here.

### 1. Locked Decision That Changes
- `project_context.md` **Section 4, Decision 7**: *"Public arXiv papers and public GitHub repos only. Anything else is rejected before any LLM call."*
- Allowing non-arXiv public or private PDFs weakens that gate and must explicitly define what constitutes an allowed input source (public DOI/OpenReview/preprint server vs. arbitrary local PDF).

### 2. Contract Changes Needed (`src/mesh/contracts/`, v0.1 -> v1.1 or v2.0)
- **`PaperInfo` (`ClaimsFile.paper`)**:
  - Make `arxiv_id: str | None` nullable.
  - Add `source_kind: Literal["arxiv", "pdf_upload", "doi", "openreview"]`.
  - Add `paper_id: str` (stable identifier such as `sha256:<digest>` or `doi:<doi>`) and optional `sha256: str | None`, `doi: str | None`, `source_uri: str | None`.
- **`ClaimExtractor` Protocol**:
  - Replace `extract(self, arxiv_url: str) -> ClaimsFile` with a structured input (e.g., `extract(self, source: PaperSource) -> ClaimsFile` carrying URL or local PDF path + digest + metadata), so Stage 1 can ingest non-arXiv PDFs directly without fabricating an arXiv URL.
- **`VerdictsFile`**:
  - Replace or supplement `arxiv_id: str` with `paper_id: str` (matching `ClaimsFile.paper.paper_id`).
- **`Claim.claim_id` convention**:
  - Generalize prefixes beyond `arxiv:<id>#...` (e.g., `sha256:<prefix>#tab2.r3.c2` or `doi:<doi>#tab2.r3.c2`).
- **Schema & fixtures**:
  - Bump `schema_version` (`"2.0"` recommended since `extract` signature and required fields change).
  - Re-export all schemas via `uv run python -m mesh.contracts.export_schema`.
  - Add golden fixtures for at least one non-arXiv `ClaimsFile` / `VerdictsFile`.

### 3. Additional Security & Policy Controls Required
- Explicit data-residency / confidentiality gate before any Stage 1 or Stage 3 LLM call if private PDFs are ever permitted.
- Stronger untrusted-PDF isolation (dedicated subprocess with memory/CPU/time limits if full PDF layout parsing or OCR is introduced beyond `pypdf` text extraction).
- Provenance tracking linking the uploaded PDF SHA-256 directly into `ClaimsFile` and `VerdictsFile`.

### 4. Who Must Agree
Per `project_context.md` Section 5 & `AGENTS.md`, any contract or locked-decision change requires explicit approval from **all three members** via an RFC PR updating `src/mesh/contracts/`, `contracts/schema/`, `fixtures/`, and `docs/decisions.md`:
- **Member A** — Rishow Kunwar (Stage 1: Extraction & LLM)
- **Member B** — Arnab Patra (Stage 2: Sandbox & Judge)
- **Member C** — Arghyadeep Ghosh (Platform, Reporting, Eval, Integration)

## Proposal: Passing Overlay `dependency_pins` and `env` Overrides to Stage 2 (Status: Proposed, Not Implemented)

Under frozen contracts v0.1, `Claim` and `RunConfig` have no fields for author-submitted `dependency_pins` (`name==version`) or runtime `env` overrides. During overlay approval, `mesh` currently appends validated `extra_flags` to a derived copy of `Claim.entry.argv`, while recording `dependency_pins` and redacted `env` in `runs/<job_id>/status_log.jsonl` only.

### 1. Contract Changes Needed (`src/mesh/contracts/`)
- Add an optional `overlay` / `overrides` field (e.g. `RunOverrides` model with `dependency_pins: list[str]` and `env: dict[str, str]`) on `Claim` or `RunConfig` (or extend `ClaimRunner.run()` with an optional keyword parameter).
- Enforce `name==version` syntax and a strict env-var allowlist (forbidding `LD_PRELOAD`, `PATH`, `PYTHONPATH`, and secret-bearing keys from entering sandbox containers).
- Bump `schema_version`, re-export all JSON Schemas (`uv run python -m mesh.contracts.export_schema`), and update golden fixtures.

### 2. Security & Reproducibility Controls
- Pins resolve only in **Phase A** (allowlisted PyPI egress) with recorded post-install package versions in `Verdict.env.packages`.
- Dockerfile patches remain disallowed in overlays; base-image selection stays owned by Member B.
- Any env override must be echoed (with sensitive values redacted) into `Verdict` provenance and the report `History` section.

### 3. Who Must Agree
Requires explicit approval from **all three members** via an RFC PR to `src/mesh/contracts/`, `contracts/schema/`, `fixtures/`, and `docs/decisions.md`:
- **Member A** — Rishow Kunwar (Stage 1: Extraction & LLM)
- **Member B** — Arnab Patra (Stage 2: Sandbox & Judge)
- **Member C** — Arghyadeep Ghosh (Platform, Reporting, Eval, Integration)
