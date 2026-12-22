"""Pydantic v2 contract models for mesh v0.1 (frozen)."""

import math
import re
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mesh.contracts.enums import (
    VERDICT_REASON_CODES,
    BenchmarkCategory,
    OutputKind,
    OutputOccurrence,
    PaperSourceKind,
    ReasonCode,
    ToleranceMode,
    VerdictKind,
)

SchemaVersion = Literal["1.0", "1.1"]

_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class _ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PaperInfo(_ContractModel):
    """Paper-level metadata stored on ClaimsFile."""

    arxiv_id: str | None = None
    title: str
    source_kind: PaperSourceKind | None = None
    source_sha256: str | None = None
    doi: str | None = None

    @model_validator(mode="after")
    def _check_paper_identity(self) -> Self:
        if self.source_kind == PaperSourceKind.PDF_UPLOAD:
            if not self.source_sha256 or not _SHA256_HEX_RE.match(self.source_sha256):
                msg = (
                    "PaperInfo with source_kind='pdf_upload' requires a valid 64-character "
                    "hex source_sha256."
                )
                raise ValueError(msg)
        else:
            if not self.arxiv_id or not self.arxiv_id.strip():
                msg = "PaperInfo requires a non-empty arxiv_id unless source_kind='pdf_upload'."
                raise ValueError(msg)
        return self


class RepoRef(_ContractModel):
    """Public GitHub repository reference pinned to a commit SHA."""

    url: str
    commit: str


class SkippedItem(_ContractModel):
    """Item Stage 1 found but could not hand to Stage 2."""

    hint: str
    reason_code: ReasonCode

    @model_validator(mode="after")
    def _check_unverifiable_reason_code(self) -> Self:
        allowed = VERDICT_REASON_CODES[VerdictKind.UNVERIFIABLE_NO_ARTIFACTS]
        if self.reason_code not in allowed:
            msg = (
                f"SkippedItem reason_code {self.reason_code!r} must be an "
                f"UNVERIFIABLE_NO_ARTIFACTS reason code: {sorted(allowed)}"
            )
            raise ValueError(msg)
        return self


class ExtractionTrace(_ContractModel):
    """Trace metadata for Stage 1 extraction."""

    model: str
    prompt_hash: str
    tokens: int = Field(ge=0)
    cost: float = Field(ge=0.0)


class PaperRef(_ContractModel):
    """Exact table cell reference inside the source paper."""

    table: str
    row_label: str
    column_label: str
    cell_text: str
    cell_unit: str
    page_number: int | None = Field(default=None, ge=1)
    bbox: tuple[float, float, float, float] | None = None

    @model_validator(mode="after")
    def _validate_bbox(self) -> Self:
        if self.bbox is None:
            return self
        x0, y0, x1, y1 = self.bbox
        if not all(math.isfinite(coord) for coord in self.bbox):
            msg = f"PaperRef bbox coordinates must be finite numbers, got {self.bbox!r}."
            raise ValueError(msg)
        if x1 <= x0 or y1 <= y0:
            msg = (
                f"PaperRef bbox must satisfy x1 > x0 and y1 > y0 (PDF user-space points), "
                f"got {self.bbox!r}."
            )
            raise ValueError(msg)
        return self


class Tolerance(_ContractModel):
    """Tolerance mode and threshold applied when comparing measured vs reported."""

    mode: ToleranceMode
    value: float = Field(ge=0.0)


class OutputSpec(_ContractModel):
    """How Stage 2 parses the target metric from command output."""

    kind: OutputKind
    pattern: str
    occurrence: OutputOccurrence = OutputOccurrence.ONLY

    @model_validator(mode="after")
    def _validate_regex_pattern(self) -> Self:
        if self.kind != OutputKind.REGEX:
            return self
        try:
            compiled = re.compile(self.pattern)
        except re.error as exc:
            msg = f"Invalid regex output pattern {self.pattern!r}: {exc}"
            raise ValueError(msg) from exc
        if compiled.groups != 1:
            msg = (
                f"Regex output pattern {self.pattern!r} must have exactly 1 capture group, "
                f"found {compiled.groups}."
            )
            raise ValueError(msg)
        return self


class EntrySpec(_ContractModel):
    """Allowlisted command specification executed in Stage 2."""

    argv: list[str]
    cwd: str
    timeout_s: int = Field(gt=0)
    seed: int | None
    deterministic: bool
    output: OutputSpec


class NeedsSpec(_ContractModel):
    """Hardware and external artifact requirements for running a claim."""

    gpu: bool
    artifacts: list[str]


class Provenance(_ContractModel):
    """Model provenance recorded for an extracted claim."""

    model: str
    prompt_hash: str
    confidence: float = Field(ge=0.0, le=1.0)


class Claim(_ContractModel):
    """Single reproducible numeric claim extracted from a paper table cell."""

    schema_version: SchemaVersion
    claim_id: str
    paper_ref: PaperRef
    dataset: str
    metric: str
    reported: float
    reported_resolution: float = Field(gt=0.0)
    tolerance: Tolerance
    entry: EntrySpec
    needs: NeedsSpec
    provenance: Provenance


class ClaimsFile(_ContractModel):
    """Stage 1 output contract consumed by the orchestrator and Stage 2."""

    schema_version: SchemaVersion
    paper: PaperInfo
    repo: RepoRef | None
    claims: list[Claim]
    skipped: list[SkippedItem]
    extraction_trace: ExtractionTrace


class RunRecord(_ContractModel):
    """Execution telemetry for a single sandbox run."""

    exit_code: int
    wall_s: float = Field(ge=0.0)
    peak_mem_mb: float = Field(ge=0.0)
    log_uri: str


class EnvSnapshot(_ContractModel):
    """Environment snapshot captured during Stage 2 execution."""

    image_digest: str
    python: str
    packages: dict[str, str]
    commit: str


class Verdict(_ContractModel):
    """Stage 2 output contract for a single claim or skipped item."""

    schema_version: SchemaVersion
    claim_id: str
    verdict: VerdictKind
    reason_code: ReasonCode
    reported: float | None
    measured_runs: list[float]
    measured_agg: float | None
    delta: float | None
    tolerance_applied: Tolerance | None
    commands_run: list[list[str]]
    runs: list[RunRecord]
    env: EnvSnapshot
    seed: int | None
    traceback: str | None
    judge_version: str

    @model_validator(mode="after")
    def _check_reason_code_matches_verdict(self) -> Self:
        allowed = VERDICT_REASON_CODES[self.verdict]
        if self.reason_code not in allowed:
            msg = (
                f"reason_code {self.reason_code!r} is invalid for verdict "
                f"{self.verdict!r}; allowed: {sorted(allowed)}"
            )
            raise ValueError(msg)
        return self


class VerdictsFile(_ContractModel):
    """Wrapper around Stage 2 verdicts plus minimal job metadata."""

    schema_version: SchemaVersion
    job_id: str
    arxiv_id: str | None = None
    created_at: str
    verdicts: list[Verdict]
    paper_id: str | None = None


class BenchmarkCase(_ContractModel):
    """Evaluation harness case definition."""

    schema_version: SchemaVersion
    case_id: str
    description: str
    category: BenchmarkCategory
    repo: RepoRef | str
    claim: Claim | str
    mutation: str | None
    expected_verdict: VerdictKind
    expected_reason_code: ReasonCode

    @model_validator(mode="after")
    def _check_expected_reason_code_matches_verdict(self) -> Self:
        allowed = VERDICT_REASON_CODES[self.expected_verdict]
        if self.expected_reason_code not in allowed:
            msg = (
                f"expected_reason_code {self.expected_reason_code!r} is invalid for "
                f"expected_verdict {self.expected_verdict!r}; allowed: {sorted(allowed)}"
            )
            raise ValueError(msg)
        return self


class RunConfig(_ContractModel):
    """Runtime limits, caching, and network policy passed to ClaimRunner."""

    timeout_s: int = Field(gt=0)
    n_runs: int = Field(ge=1)
    cache_dir: str
    max_cpus: float = Field(gt=0.0)
    max_mem_mb: int = Field(gt=0)
    pids_limit: int = Field(gt=0)
    allowlist_hosts: list[str]
    offline_phase_b: bool = True
