"""Structural stage interfaces for the mesh pipeline."""

from pathlib import Path
from typing import Protocol, runtime_checkable

from mesh.contracts.models import Claim, ClaimsFile, RunConfig, Verdict, VerdictsFile


@runtime_checkable
class ClaimExtractor(Protocol):
    """Stage 1 interface: extract structured claims from a public arXiv URL."""

    def extract(self, arxiv_url: str) -> ClaimsFile: ...


@runtime_checkable
class PdfClaimExtractor(Protocol):
    """Optional Stage 1 extension: extract claims directly from a local PDF file."""

    def extract_pdf(
        self,
        pdf_path: Path,
        *,
        repo_url: str | None = None,
        source_sha256: str | None = None,
    ) -> ClaimsFile: ...


@runtime_checkable
class ClaimRunner(Protocol):
    """Stage 2 interface: execute a claim in the sandbox and emit a Verdict."""

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict: ...


@runtime_checkable
class Reporter(Protocol):
    """Stage 3 interface: render report artifacts from claims and verdicts."""

    def render(self, claims_file: ClaimsFile, verdicts_file: VerdictsFile) -> dict[str, str]: ...
