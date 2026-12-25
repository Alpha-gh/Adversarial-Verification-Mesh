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

## RFC Implemented on Branch `c/non-arxiv-pdf`: Additive Non-arXiv PDF Support (`schema_version` `"1.1"`)

**Status**: Proposed on branch `c/non-arxiv-pdf` and now **merged on `main`** (`SchemaVersion = Literal["1.0", "1.1"]`, `PaperSourceKind`, and `PdfClaimExtractor` are present in `src/mesh/contracts/`). Original RFC proposal text preserved below.

### 1. Locked Decision Amended
- `project_context.md` **Section 4, Decision 7**: *"Public arXiv papers and public GitHub repos only. Anything else is rejected before any LLM call."*
- Amended on this branch to allow **public non-arXiv PDF uploads** only when:
  1. The user supplies `--confirm-public` (or `confirm_public=true` on `POST /jobs/upload`), explicitly confirming the paper's text may be sent to the LLM.
  2. Any `--repo-url` is validated as a public `github.com/<owner>/<repo>` URL.
  3. All existing untrusted-PDF safety checks (20 MB size cap, `%PDF` magic bytes, 200-page limit, 5s parse timeout, SHA-256 recorded in `trace.jsonl`) pass before any extractor call.

### 2. Action Required From Teammates
- **Approval required before merge**:
  - **Member A — Rishow Kunwar** (Stage 1: Extraction & LLM)
  - **Member B — Arnab Patra** (Stage 2: Sandbox & Judge)
- **Note for Member A**: Real PDF table extraction (`PdfClaimExtractor.extract_pdf` in `src/mesh/ingest` and `src/mesh/extractor`) is **yours** to implement. This branch only adds the backward-compatible `PdfClaimExtractor` Protocol, orchestrator routing, and stub fixture (`fixtures/claims_pdf_upload.json`).

### 3. Backward Compatibility
- `SchemaVersion` accepts both `"1.0"` and `"1.1"`.
- `ClaimExtractor` Protocol is unchanged (existing implementations remain compatible with `isinstance(..., ClaimExtractor)`).
- Every existing `"1.0"` fixture (`claims.json`, `verdicts.json`, `case_*.yaml`) validates unchanged.
- `contracts/schema/*.schema.json` regenerated via `uv run python -m mesh.contracts.export_schema`.

### 4. Exact Diff (`git diff main -- src/mesh/contracts`)
```diff
diff --git a/src/mesh/contracts/__init__.py b/src/mesh/contracts/__init__.py
index ed1f581..0fb11bf 100644
--- a/src/mesh/contracts/__init__.py
+++ b/src/mesh/contracts/__init__.py
@@ -4,6 +4,7 @@ from mesh.contracts.enums import (
     VERDICT_REASON_CODES,
     BenchmarkCategory,
     OutputKind,
+    PaperSourceKind,
     ReasonCode,
     ToleranceMode,
     VerdictKind,
@@ -28,7 +29,7 @@ from mesh.contracts.models import (
     Verdict,
     VerdictsFile,
 )
-from mesh.contracts.protocols import ClaimExtractor, ClaimRunner, Reporter
+from mesh.contracts.protocols import ClaimExtractor, ClaimRunner, PdfClaimExtractor, Reporter
 
 __all__ = [
     "VERDICT_REASON_CODES",
@@ -46,6 +47,8 @@ __all__ = [
     "OutputSpec",
     "PaperInfo",
     "PaperRef",
+    "PaperSourceKind",
+    "PdfClaimExtractor",
     "Provenance",
     "ReasonCode",
     "RepoRef",
diff --git a/src/mesh/contracts/enums.py b/src/mesh/contracts/enums.py
index 99de2c5..8376edc 100644
--- a/src/mesh/contracts/enums.py
+++ b/src/mesh/contracts/enums.py
@@ -92,3 +92,10 @@ class BenchmarkCategory(StrEnum):
 
     SEEDED_ERROR = "seeded_error"
     VALID_CONTROL = "valid_control"
+
+
+class PaperSourceKind(StrEnum):
+    """Origin kind of a paper submitted to the mesh pipeline."""
+
+    ARXIV = "arxiv"
+    PDF_UPLOAD = "pdf_upload"
diff --git a/src/mesh/contracts/models.py b/src/mesh/contracts/models.py
index ac214e3..4211204 100644
--- a/src/mesh/contracts/models.py
+++ b/src/mesh/contracts/models.py
@@ -1,5 +1,6 @@
 """Pydantic v2 contract models for mesh v0.1 (frozen)."""
 
+import re
 from typing import Literal, Self
 
 from pydantic import BaseModel, ConfigDict, Field, model_validator
@@ -8,12 +9,15 @@ from mesh.contracts.enums import (
     VERDICT_REASON_CODES,
     BenchmarkCategory,
     OutputKind,
+    PaperSourceKind,
     ReasonCode,
     ToleranceMode,
     VerdictKind,
 )
 
-SchemaVersion = Literal["1.0"]
+SchemaVersion = Literal["1.0", "1.1"]
+
+_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
 
 
 class _ContractModel(BaseModel):
@@ -23,8 +27,26 @@ class _ContractModel(BaseModel):
 class PaperInfo(_ContractModel):
     """Paper-level metadata stored on ClaimsFile."""
 
-    arxiv_id: str
+    arxiv_id: str | None = None
     title: str
+    source_kind: PaperSourceKind | None = None
+    source_sha256: str | None = None
+    doi: str | None = None
+
+    @model_validator(mode="after")
+    def _check_paper_identity(self) -> Self:
+        if self.source_kind == PaperSourceKind.PDF_UPLOAD:
+            if not self.source_sha256 or not _SHA256_HEX_RE.match(self.source_sha256):
+                msg = (
+                    "PaperInfo with source_kind='pdf_upload' requires a valid 64-character "
+                    "hex source_sha256."
+                )
+                raise ValueError(msg)
+        else:
+            if not self.arxiv_id or not self.arxiv_id.strip():
+                msg = "PaperInfo requires a non-empty arxiv_id unless source_kind='pdf_upload'."
+                raise ValueError(msg)
+        return self
 
 
 class RepoRef(_ContractModel):
@@ -192,9 +214,10 @@ class VerdictsFile(_ContractModel):
 
     schema_version: SchemaVersion
     job_id: str
-    arxiv_id: str
+    arxiv_id: str | None = None
     created_at: str
     verdicts: list[Verdict]
+    paper_id: str | None = None
 
 
 class BenchmarkCase(_ContractModel):
diff --git a/src/mesh/contracts/protocols.py b/src/mesh/contracts/protocols.py
index 155d442..a32ce5e 100644
--- a/src/mesh/contracts/protocols.py
+++ b/src/mesh/contracts/protocols.py
@@ -1,5 +1,6 @@
 """Structural stage interfaces for the mesh pipeline."""
 
+from pathlib import Path
 from typing import Protocol, runtime_checkable
 
 from mesh.contracts.models import Claim, ClaimsFile, RunConfig, Verdict, VerdictsFile
@@ -12,6 +13,19 @@ class ClaimExtractor(Protocol):
     def extract(self, arxiv_url: str) -> ClaimsFile: ...
 
 
+@runtime_checkable
+class PdfClaimExtractor(Protocol):
+    """Optional Stage 1 extension: extract claims directly from a local PDF file."""
+
+    def extract_pdf(
+        self,
+        pdf_path: Path,
+        *,
+        repo_url: str | None = None,
+        source_sha256: str | None = None,
+    ) -> ClaimsFile: ...
+
+
 @runtime_checkable
 class ClaimRunner(Protocol):
     """Stage 2 interface: execute a claim in the sandbox and emit a Verdict."""
```

## CODEOWNERS Username Resolution (2026-12-22)
Replaced the placeholder owner handles in `CODEOWNERS` with `@kunwarrishow35` (Member A), `@arnabbyte` (Member B), and `@Alpha-gh` (Member C), and removed the placeholder-instruction comments. Moved `/fixtures/repos/` below `/fixtures/` and added `@arnabbyte` ownership for `/docs/stage2.md`, `/docs/contributions/arnab-patra.md`, and `/docs/verification/stage2-member-b.md` below `/docs/` so last-match precedence preserves specific Member B rules.
