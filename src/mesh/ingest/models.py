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
