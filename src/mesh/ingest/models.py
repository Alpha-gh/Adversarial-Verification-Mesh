"""Data models for Stage 1 arXiv ingestion (self-contained, no contract imports)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SourceKind = Literal["latex", "pdf"]

LATEX_DEFAULT_CONFIDENCE: float = 1.0
PDF_DEFAULT_CONFIDENCE: float = 0.5


@dataclass(frozen=True)
class ParsedArxivInput:
    """Validated and normalized arXiv paper identifier and canonical URLs."""

    arxiv_id: str
    base_id: str
    version: int | None
    abs_url: str
    pdf_url: str
    eprint_url: str


@dataclass(frozen=True)
class PaperMetadata:
    """Basic metadata parsed from the arXiv Atom API response."""

    arxiv_id: str
    base_id: str
    version: int | None
    title: str
    authors: tuple[str, ...]
    summary: str
    published: str | None = None
    updated: str | None = None


@dataclass(frozen=True)
class FetchedPaper:
    """Result of fetching (or loading from cache) an arXiv paper."""

    metadata: PaperMetadata
    source_kind: SourceKind
    tex_files: dict[str, str]
    pdf_path: Path | None
    cache_dir: Path
    from_cache: bool


@dataclass(frozen=True)
class ParsedCellValue:
    """Structured numeric parse result for a single raw table cell."""

    value: float | None
    std: float | None
    is_percent: bool
    is_bold: bool
    reported_resolution: float | None
    text: str
    raw_text: str


@dataclass(frozen=True)
class CellProvenance:
    """Provenance metadata linking a parsed cell back to its exact source location."""

    table_label: str | None
    row: int
    column: int
    raw_text: str
    source_kind: SourceKind
    page: int | None = None


@dataclass(frozen=True)
class TableCell:
    """Single cell in a parsed table grid."""

    value: float | None
    std: float | None
    is_percent: bool
    is_bold: bool
    reported_resolution: float | None
    text: str
    provenance: CellProvenance
    row_span: int = 1
    col_span: int = 1
    is_header: bool = False
    confidence: float = LATEX_DEFAULT_CONFIDENCE


@dataclass(frozen=True)
class ParsedTable:
    """Parsed table represented as a rectangular cell grid with headers and metadata."""

    table_id: str
    label: str | None
    caption: str | None
    column_headers: list[list[str]]
    row_headers: list[str]
    rows: list[list[TableCell]]
    source_kind: SourceKind = "latex"
    confidence: float = LATEX_DEFAULT_CONFIDENCE
    page: int | None = None
    source_file: str | None = None
    header_row_count: int = 0
    warnings: list[str] = field(default_factory=list)


LinkSource = Literal["abstract", "footnote", "body", "readme"]
ReconStatus = Literal["OK", "NO_REPO"]
ReconReasonCode = Literal["NO_REPO"]


@dataclass(frozen=True)
class ParsedGitHubRepo:
    """Validated public github.com repository identifier."""

    owner: str
    repo: str
    slug: str
    canonical_url: str


@dataclass(frozen=True)
class RepoLinkHit:
    """Single extracted GitHub repository URL occurrence inside paper/README text."""

    url: str
    slug: str
    source: LinkSource
    context: str
    position: int = 0


@dataclass(frozen=True)
class RepoCandidate:
    """Ranked candidate GitHub repository extracted from paper text."""

    repo: ParsedGitHubRepo
    score: float
    reasons: tuple[str, ...]
    sources: tuple[LinkSource, ...]
    hit_count: int


@dataclass(frozen=True)
class ReleaseAsset:
    """Metadata for a single GitHub release asset (never downloaded or executed)."""

    tag_name: str
    name: str
    content_type: str
    size_bytes: int
    download_url: str


@dataclass(frozen=True)
class RequirementFile:
    """Detected dependency/build manifest path with optional bounded plain-text content."""

    path: str
    content: str | None = None


@dataclass(frozen=True)
class ScriptFile:
    """Bounded plain-text snippet of a repository script (UNTRUSTED DATA only)."""

    path: str
    content: str


@dataclass(frozen=True)
class RepoReconResult:
    """Result of GitHub reconnaissance for a paper (or explicit repo URL).

    ``readme`` and requirement file contents are UNTRUSTED plain text data only.
    """

    status: ReconStatus
    reason_code: ReconReasonCode | None
    detail: str
    repo: ParsedGitHubRepo | None = None
    default_branch: str | None = None
    commit_sha: str | None = None
    description: str = ""
    stars: int | None = None
    license_spdx: str | None = None
    archived: bool = False
    readme: str = ""
    file_tree: tuple[str, ...] = ()
    tree_truncated: bool = False
    requirement_files: tuple[RequirementFile, ...] = ()
    script_names: tuple[str, ...] = ()
    release_assets: tuple[ReleaseAsset, ...] = ()
    script_contents: tuple[ScriptFile, ...] = ()
    candidates: tuple[RepoCandidate, ...] = ()
    warnings: tuple[str, ...] = ()
