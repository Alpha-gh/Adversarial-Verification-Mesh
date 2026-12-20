"""Stage 1 arXiv ingestion: input guard, cached fetcher, LaTeX & PDF table parsers."""

from mesh.ingest.cells import clean_cell_text, detect_resolution, parse_cell_value
from mesh.ingest.fetcher import (
    ArchiveSecurityError,
    ArxivFetcher,
    FetchError,
    HttpResponse,
    extract_safe_tex_files,
    parse_arxiv_metadata_xml,
)
from mesh.ingest.guard import (
    InvalidArxivInputError,
    parse_arxiv_input,
    validate_arxiv_input,
)
from mesh.ingest.latex_parser import parse_latex_tables, strip_latex_comments
from mesh.ingest.models import (
    LATEX_DEFAULT_CONFIDENCE,
    PDF_DEFAULT_CONFIDENCE,
    CellProvenance,
    FetchedPaper,
    PaperMetadata,
    ParsedArxivInput,
    ParsedCellValue,
    ParsedTable,
    SourceKind,
    TableCell,
)
from mesh.ingest.pdf_parser import MissingDependencyError, parse_pdf_tables

__all__ = [
    "LATEX_DEFAULT_CONFIDENCE",
    "PDF_DEFAULT_CONFIDENCE",
    "ArchiveSecurityError",
    "ArxivFetcher",
    "CellProvenance",
    "FetchError",
    "FetchedPaper",
    "HttpResponse",
    "InvalidArxivInputError",
    "MissingDependencyError",
    "PaperMetadata",
    "ParsedArxivInput",
    "ParsedCellValue",
    "ParsedTable",
    "SourceKind",
    "TableCell",
    "clean_cell_text",
    "detect_resolution",
    "extract_safe_tex_files",
    "parse_arxiv_input",
    "parse_arxiv_metadata_xml",
    "parse_cell_value",
    "parse_latex_tables",
    "parse_pdf_tables",
    "strip_latex_comments",
    "validate_arxiv_input",
]
