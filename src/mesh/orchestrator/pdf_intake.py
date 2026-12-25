"""Untrusted arXiv PDF intake: validate, extract page-1 arXiv ID, and persist under input/."""

from __future__ import annotations

import hashlib
import io
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from mesh.orchestrator.guard import (
    _ARXIV_ID_CORE,
    arxiv_id_to_abs_url,
    validate_arxiv_id,
)
from mesh.orchestrator.settings import PdfSettings

PDF_MAGIC_BYTES = b"%PDF"
_ARXIV_STAMP_RE = re.compile(rf"arXiv:\s*({_ARXIV_ID_CORE})(?:\s*\[[^\]]+\])?", re.IGNORECASE)
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-]")


class PdfIntakeError(ValueError):
    """Base error for rejected PDF uploads."""


class InvalidPdfError(PdfIntakeError):
    """Raised when uploaded bytes are not a readable PDF document."""


class PdfTooLargeError(PdfIntakeError):
    """Raised when an uploaded PDF exceeds the configured byte limit."""


class PdfPageLimitError(PdfIntakeError):
    """Raised when an uploaded PDF has zero pages or exceeds the page limit."""


class PdfParseTimeoutError(PdfIntakeError):
    """Raised when PDF text extraction exceeds the configured time limit."""


class ArxivIdNotFoundError(PdfIntakeError):
    """Raised when no arXiv identifier stamp is found on page 1."""


@dataclass(frozen=True)
class PdfIntakeResult:
    """Validated metadata extracted from an uploaded PDF."""

    arxiv_id: str | None
    canonical_url: str
    sha256: str
    size_bytes: int
    page_count: int
    filename: str
    source: Literal["stamp", "override", "pdf_upload"]
    source_kind: Literal["arxiv", "pdf_upload"] = "arxiv"


def sanitize_pdf_filename(raw_name: str | None) -> str:
    """Return a safe basename ending in .pdf for storage under runs/<job_id>/input/."""
    base = Path(raw_name).name if raw_name else "paper.pdf"
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        cleaned = "paper"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned


def extract_arxiv_stamp(first_page_text: str) -> str | None:
    """Find an arXiv identifier stamp on page 1 text (modern or old-style)."""
    match = _ARXIV_STAMP_RE.search(first_page_text)
    if match is None:
        return None
    return match.group(1)


def _read_page_count_and_first_text(data: bytes, *, extract_text: bool) -> tuple[int, str]:
    """Parse PDF structure and optionally extract text from page 1 only."""
    reader = PdfReader(io.BytesIO(data), strict=False)
    page_count = len(reader.pages)
    first_text = ""
    if extract_text and page_count >= 1:
        first_text = reader.pages[0].extract_text() or ""
    return page_count, first_text


def _parse_with_timeout(
    data: bytes,
    *,
    extract_text: bool,
    timeout_s: float,
) -> tuple[int, str]:
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(_read_page_count_and_first_text, data, extract_text=extract_text)
    try:
        return future.result(timeout=timeout_s)
    except FuturesTimeoutError as exc:
        msg = f"PDF parsing exceeded time limit of {timeout_s}s."
        raise PdfParseTimeoutError(msg) from exc
    except PdfIntakeError:
        raise
    except (PdfReadError, OSError, ValueError) as exc:
        msg = f"Uploaded file is not a valid readable PDF: {exc}"
        raise InvalidPdfError(msg) from exc
    except Exception as exc:
        if isinstance(exc, MemoryError):
            raise
        msg = f"Uploaded file is not a valid readable PDF ({type(exc).__name__}): {exc}"
        raise InvalidPdfError(msg) from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def validate_and_inspect_pdf(
    data: bytes,
    *,
    filename: str | None = None,
    pdf_settings: PdfSettings | None = None,
    arxiv_id_override: str | None = None,
    allow_non_arxiv: bool = False,
) -> PdfIntakeResult:
    """Validate untrusted PDF bytes and resolve the canonical arXiv abs URL.

    Never renders images, runs JavaScript, or reads text beyond page 1.
    """
    settings = pdf_settings or PdfSettings()
    safe_name = sanitize_pdf_filename(filename)

    size_bytes = len(data)
    if size_bytes > settings.max_bytes:
        msg = f"PDF file exceeds maximum allowed size ({size_bytes} > {settings.max_bytes} bytes)."
        raise PdfTooLargeError(msg)

    if not data.startswith(PDF_MAGIC_BYTES):
        msg = f"File {safe_name!r} is not a valid PDF (missing %PDF header magic bytes)."
        raise InvalidPdfError(msg)

    need_text = arxiv_id_override is None
    page_count, first_text = _parse_with_timeout(
        data,
        extract_text=need_text,
        timeout_s=settings.parse_timeout_s,
    )

    if page_count < 1:
        msg = f"PDF {safe_name!r} contains no pages."
        raise PdfPageLimitError(msg)
    if page_count > settings.max_pages:
        msg = (
            f"PDF {safe_name!r} has {page_count} pages, exceeding the limit of "
            f"{settings.max_pages}."
        )
        raise PdfPageLimitError(msg)

    sha256_digest = hashlib.sha256(data).hexdigest()

    if arxiv_id_override is not None:
        validated_id = validate_arxiv_id(arxiv_id_override)
        arxiv_id: str | None = validated_id
        canonical_url = arxiv_id_to_abs_url(validated_id)
        source: Literal["stamp", "override", "pdf_upload"] = "override"
        source_kind: Literal["arxiv", "pdf_upload"] = "arxiv"
    else:
        found = extract_arxiv_stamp(first_page_text=first_text)
        if found is None:
            if not allow_non_arxiv:
                msg = (
                    "No arXiv identifier stamp found on page 1. Only arXiv papers are supported. "
                    "If this is an arXiv PDF without a standard stamp, pass --arxiv-id <id>."
                )
                raise ArxivIdNotFoundError(msg)
            arxiv_id = None
            canonical_url = f"pdf:{sha256_digest[:12]}"
            source = "pdf_upload"
            source_kind = "pdf_upload"
        else:
            arxiv_id = validate_arxiv_id(found)
            canonical_url = arxiv_id_to_abs_url(arxiv_id)
            source = "stamp"
            source_kind = "arxiv"

    return PdfIntakeResult(
        arxiv_id=arxiv_id,
        canonical_url=canonical_url,
        sha256=sha256_digest,
        size_bytes=size_bytes,
        page_count=page_count,
        filename=safe_name,
        source=source,
        source_kind=source_kind,
    )


def load_pdf_bytes_from_path(path: Path, *, max_bytes: int) -> bytes:
    """Safely read PDF bytes from disk, rejecting missing or oversized files."""
    if not path.is_file():
        msg = f"PDF file not found: {path}"
        raise InvalidPdfError(msg)
    file_size = path.stat().st_size
    if file_size > max_bytes:
        msg = f"PDF file exceeds maximum allowed size ({file_size} > {max_bytes} bytes)."
        raise PdfTooLargeError(msg)
    with path.open("rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        msg = f"PDF file exceeds maximum allowed size (> {max_bytes} bytes)."
        raise PdfTooLargeError(msg)
    return data


def store_pdf_input(data: bytes, *, filename: str, input_dir: Path) -> Path:
    """Store validated PDF bytes under runs/<job_id>/input/<safe_filename>."""
    safe_name = sanitize_pdf_filename(filename)
    input_dir.mkdir(parents=True, exist_ok=True)
    dest = input_dir / safe_name
    dest.write_bytes(data)
    return dest
