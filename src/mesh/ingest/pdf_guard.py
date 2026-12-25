"""Untrusted uploaded PDF guard with SHA-256 verification and isolated child parsing."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mesh.ingest.models import CellProvenance, ParsedTable, TableCell
from mesh.ingest.pdf_parser import MissingDependencyError

PDF_MAGIC_BYTES = b"%PDF"
DEFAULT_MAX_PDF_BYTES = 20 * 1024 * 1024
DEFAULT_MAX_PDF_PAGES = 200
DEFAULT_PARSE_TIMEOUT_S = 60.0
DEFAULT_MAX_MEMORY_MB = 512
DEFAULT_MIN_TEXT_CHARS = 1
MAX_TITLE_LENGTH = 200

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_WHITESPACE_RE = re.compile(r"\s+")
_SKIP_TITLE_LINE_RE = re.compile(r"^(?:arxiv:|https?://|doi:|page\s+\d+|\d+$)", re.IGNORECASE)
_CLEAN_ENV_ALLOWLIST = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "LOCALAPPDATA",
    "LANG",
    "LC_ALL",
    "HOME",
    "PYTHONPATH",
    "PYTHONIOENCODING",
)

# Windows Job Object constants (stdlib ctypes; zero new dependencies).
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


class PdfGuardError(ValueError):
    """Base error for rejected uploaded PDF files."""


class InvalidPdfFileError(PdfGuardError):
    """Raised when path/bytes are not a valid readable regular PDF file."""


class PdfTooLargeError(PdfGuardError):
    """Raised when an uploaded PDF exceeds the configured byte limit."""


class PdfPageLimitError(PdfGuardError):
    """Raised when an uploaded PDF has 0 pages or exceeds the configured page cap."""


class PdfEncryptedError(PdfGuardError):
    """Raised when an uploaded PDF is encrypted."""


class PdfHashMismatchError(PdfGuardError):
    """Raised when computed SHA-256 disagrees with the caller-supplied digest."""


class PdfScannedError(PdfGuardError):
    """Raised when a PDF has no selectable text layer (likely scanned)."""


class PdfParseTimeoutError(PdfGuardError):
    """Raised when PDF child-process parsing exceeds the configured timeout."""


class PdfMemoryLimitError(PdfGuardError):
    """Raised when PDF child-process parsing exceeds the configured memory limit."""


@dataclass(frozen=True)
class PdfGuardSettings:
    """Safety limits enforced before and during untrusted PDF parsing."""

    max_bytes: int = DEFAULT_MAX_PDF_BYTES
    max_pages: int = DEFAULT_MAX_PDF_PAGES
    parse_timeout_s: float = DEFAULT_PARSE_TIMEOUT_S
    max_memory_mb: int = DEFAULT_MAX_MEMORY_MB
    min_text_chars: int = DEFAULT_MIN_TEXT_CHARS
    max_title_length: int = MAX_TITLE_LENGTH


@dataclass(frozen=True)
class InspectedPdf:
    """Validated metadata, text, and tables extracted from an uploaded PDF."""

    sha256: str
    size_bytes: int
    page_count: int
    title: str
    filename: str
    first_page_text: str
    full_text: str
    tables: tuple[ParsedTable, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)


def build_clean_subprocess_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a minimal allowlisted environment excluding all API keys and secrets."""
    source = base_env if base_env is not None else os.environ
    clean: dict[str, str] = {}
    for key in _CLEAN_ENV_ALLOWLIST:
        val = source.get(key)
        if val is not None:
            clean[key] = val
    # Ensure mesh package is importable even if caller ran outside editable path.
    pkg_src = str(Path(__file__).resolve().parents[2])
    existing_pp = clean.get("PYTHONPATH", "")
    if existing_pp:
        clean["PYTHONPATH"] = f"{pkg_src}{os.pathsep}{existing_pp}"
    else:
        clean["PYTHONPATH"] = pkg_src
    clean["PYTHONIOENCODING"] = "utf-8"
    return clean


def sanitize_pdf_title(raw_title: str, *, max_length: int = MAX_TITLE_LENGTH) -> str:
    """Strip control characters, collapse whitespace, and cap length for display only."""
    cleaned = _CONTROL_CHARS_RE.sub(" ", raw_title)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip()
    return cleaned


def resolve_pdf_title(
    *,
    meta_title: str,
    first_page_text: str,
    filename: str,
    max_length: int = MAX_TITLE_LENGTH,
) -> str:
    """Resolve sanitized display title: metadata -> page 1 line -> basename."""
    cleaned_meta = sanitize_pdf_title(meta_title, max_length=max_length)
    if cleaned_meta and cleaned_meta.lower() not in {"untitled", "unknown", "none"}:
        return cleaned_meta

    for line in first_page_text.splitlines():
        candidate = sanitize_pdf_title(line, max_length=max_length)
        if len(candidate) >= 4 and _SKIP_TITLE_LINE_RE.match(candidate) is None:
            return candidate

    return sanitize_pdf_title(Path(filename).name, max_length=max_length) or "uploaded.pdf"


def _validate_and_hash_file(
    pdf_path: Path,
    *,
    expected_sha256: str | None,
    max_bytes: int,
) -> tuple[Path, str, int]:
    raw_str = str(pdf_path)
    if "\x00" in raw_str:
        msg = "PDF path must not contain NUL bytes."
        raise InvalidPdfFileError(msg)

    path = Path(pdf_path)
    try:
        st = path.lstat()
    except OSError as exc:
        msg = f"PDF file not found or unreadable: {path.name}"
        raise InvalidPdfFileError(msg) from exc

    if path.is_symlink():
        msg = f"Refusing symlink PDF path: {path.name}"
        raise InvalidPdfFileError(msg)

    # stat.S_ISREG check ensures directories, FIFOs, devices are rejected.
    import stat

    if not stat.S_ISREG(st.st_mode):
        msg = f"PDF path must be a regular file: {path.name}"
        raise InvalidPdfFileError(msg)

    if st.st_size > max_bytes:
        msg = f"PDF exceeds maximum allowed size ({st.st_size} > {max_bytes} bytes)."
        raise PdfTooLargeError(msg)

    hasher = hashlib.sha256()
    total_read = 0
    first_chunk = b""
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            if not first_chunk:
                first_chunk = chunk[: len(PDF_MAGIC_BYTES)]
            total_read += len(chunk)
            if total_read > max_bytes:
                msg = f"PDF exceeds maximum allowed size (> {max_bytes} bytes)."
                raise PdfTooLargeError(msg)
            hasher.update(chunk)

    if not first_chunk.startswith(PDF_MAGIC_BYTES):
        msg = f"File {path.name!r} is not a valid PDF (missing %PDF magic bytes)."
        raise InvalidPdfFileError(msg)

    digest = hasher.hexdigest()
    if expected_sha256 is not None:
        cleaned_expected = expected_sha256.strip().lower()
        if not _SHA256_RE.match(cleaned_expected):
            msg = "Supplied source_sha256 is not a valid 64-character hex digest."
            raise PdfHashMismatchError(msg)
        if digest != cleaned_expected:
            msg = f"PDF SHA-256 mismatch: expected {cleaned_expected}, computed {digest}."
            raise PdfHashMismatchError(msg)

    return path.resolve(), digest, total_read


def _deserialize_table(raw: Mapping[str, Any]) -> ParsedTable:
    rows: list[list[TableCell]] = []
    for raw_row in raw.get("rows", []):
        row_cells: list[TableCell] = []
        for raw_cell in raw_row:
            prov_raw = raw_cell["provenance"]
            prov = CellProvenance(
                table_label=prov_raw["table_label"],
                row=int(prov_raw["row"]),
                column=int(prov_raw["column"]),
                raw_text=str(prov_raw["raw_text"]),
                source_kind=prov_raw["source_kind"],
                page=prov_raw.get("page"),
            )
            row_cells.append(
                TableCell(
                    value=raw_cell["value"],
                    std=raw_cell["std"],
                    is_percent=bool(raw_cell["is_percent"]),
                    is_bold=bool(raw_cell["is_bold"]),
                    reported_resolution=raw_cell["reported_resolution"],
                    text=str(raw_cell["text"]),
                    provenance=prov,
                    row_span=int(raw_cell.get("row_span", 1)),
                    col_span=int(raw_cell.get("col_span", 1)),
                    is_header=bool(raw_cell.get("is_header", False)),
                    confidence=float(raw_cell.get("confidence", 0.5)),
                )
            )
        rows.append(row_cells)

    return ParsedTable(
        table_id=str(raw["table_id"]),
        label=raw.get("label"),
        caption=raw.get("caption"),
        column_headers=[[str(c) for c in r] for r in raw.get("column_headers", [])],
        row_headers=[str(h) for h in raw.get("row_headers", [])],
        rows=rows,
        source_kind=raw.get("source_kind", "pdf"),
        confidence=float(raw.get("confidence", 0.5)),
        page=raw.get("page"),
        source_file=raw.get("source_file"),
        header_row_count=int(raw.get("header_row_count", 0)),
        warnings=[str(w) for w in raw.get("warnings", [])],
    )


def _attach_windows_job_memory_limit(
    proc: subprocess.Popen[bytes], max_memory_mb: int
) -> int | None:
    """Attach a Windows Job Object with process memory cap via stdlib ctypes.

    Returns the open job handle on success (caller must CloseHandle), or ``None``
    when not on Windows or if the OS rejects Job Object setup.
    """
    if sys.platform != "win32" or max_memory_mb <= 0:
        return None
    proc_handle = getattr(proc, "_handle", None)
    if proc_handle is None:
        return None

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _BasicLimitInfo(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class _ExtendedLimitInfo(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimitInfo),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        info = _ExtendedLimitInfo()
        info.BasicLimitInformation.LimitFlags = (
            _JOB_OBJECT_LIMIT_PROCESS_MEMORY | _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        info.ProcessMemoryLimit = max_memory_mb * 1024 * 1024

        ok_set = kernel32.SetInformationJobObject(
            ctypes.c_void_p(job),
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok_set:
            kernel32.CloseHandle(ctypes.c_void_p(job))
            return None

        ok_assign = kernel32.AssignProcessToJobObject(
            ctypes.c_void_p(job),
            ctypes.c_void_p(int(proc_handle)),
        )
        if not ok_assign:
            kernel32.CloseHandle(ctypes.c_void_p(job))
            return None
        return int(job)
    except (OSError, AttributeError, ValueError):
        return None


def _close_windows_handle(handle: int | None) -> None:
    if handle is None or sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle(ctypes.c_void_p(handle))
    except OSError:
        pass


def inspect_pdf(
    pdf_path: Path,
    *,
    source_sha256: str | None = None,
    settings: PdfGuardSettings | None = None,
    extract_tables: bool = True,
) -> InspectedPdf:
    """Validate an uploaded PDF and parse text/tables in an isolated child process.

    Never executes anything from the PDF and never logs paper text.
    """
    cfg = settings or PdfGuardSettings()
    resolved_path, digest, size_bytes = _validate_and_hash_file(
        pdf_path,
        expected_sha256=source_sha256,
        max_bytes=cfg.max_bytes,
    )
    safe_filename = Path(pdf_path).name

    cmd = [
        sys.executable,
        "-m",
        "mesh.ingest._pdf_worker",
        str(resolved_path),
        "--max-pages",
        str(cfg.max_pages),
        "--max-memory-mb",
        str(cfg.max_memory_mb),
        "--min-text-chars",
        str(cfg.min_text_chars),
    ]
    if extract_tables:
        cmd.append("--extract-tables")

    proc = subprocess.Popen(
        cmd,
        env=build_clean_subprocess_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
    )
    job_handle = _attach_windows_job_memory_limit(proc, cfg.max_memory_mb)
    warnings: list[str] = []
    if sys.platform == "win32" and job_handle is None:
        warnings.append("Windows Job Object memory limit could not be attached.")

    try:
        stdout_bytes, _stderr_bytes = proc.communicate(timeout=cfg.parse_timeout_s)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        proc.communicate()
        msg = (
            f"PDF took too long to parse "
            f"(exceeded the {cfg.parse_timeout_s:.1f}s parse time limit)."
        )
        raise PdfParseTimeoutError(msg) from exc
    finally:
        _close_windows_handle(job_handle)

    if not stdout_bytes:
        msg = f"PDF parser subprocess exited unexpectedly (code {proc.returncode})."
        raise InvalidPdfFileError(msg)

    try:
        result = json.loads(stdout_bytes.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        msg = "PDF parser subprocess returned unreadable output."
        raise InvalidPdfFileError(msg) from exc

    if not isinstance(result, dict):
        raise InvalidPdfFileError("PDF parser subprocess returned unexpected payload.")

    if not result.get("ok"):
        kind = str(result.get("error_kind", "invalid"))
        message = str(result.get("message", "PDF rejected."))
        if kind == "encrypted":
            raise PdfEncryptedError(message)
        if kind == "page_limit":
            raise PdfPageLimitError(message)
        if kind == "scanned":
            raise PdfScannedError(message)
        if kind == "memory":
            raise PdfMemoryLimitError(message)
        if kind == "missing_dependency":
            raise MissingDependencyError(message)
        raise InvalidPdfFileError(message)

    first_page_text = str(result.get("first_page_text", ""))
    full_text = str(result.get("full_text", ""))
    title = resolve_pdf_title(
        meta_title=str(result.get("raw_meta_title", "")),
        first_page_text=first_page_text,
        filename=safe_filename,
        max_length=cfg.max_title_length,
    )
    tables = tuple(_deserialize_table(t) for t in result.get("tables", []))

    return InspectedPdf(
        sha256=digest,
        size_bytes=size_bytes,
        page_count=int(result["page_count"]),
        title=title,
        filename=safe_filename,
        first_page_text=first_page_text,
        full_text=full_text,
        tables=tables,
        warnings=tuple(warnings),
    )
