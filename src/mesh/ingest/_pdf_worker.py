"""Isolated child-process PDF parser worker (clean env, memory cap, no logging of paper text)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_TEXT_CHARS = 2 * 1024 * 1024


def _apply_posix_memory_limit(max_memory_mb: int) -> bool:
    if max_memory_mb <= 0 or sys.platform == "win32":
        return False
    try:
        import resource

        limit_bytes = max_memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))
    except (ImportError, OSError, ValueError):
        return False
    return True


def _serialize_table(table: Any) -> dict[str, Any]:
    return {
        "table_id": table.table_id,
        "label": table.label,
        "caption": table.caption,
        "column_headers": table.column_headers,
        "row_headers": table.row_headers,
        "source_kind": table.source_kind,
        "confidence": table.confidence,
        "page": table.page,
        "source_file": table.source_file,
        "header_row_count": table.header_row_count,
        "warnings": list(table.warnings),
        "rows": [
            [
                {
                    "value": cell.value,
                    "std": cell.std,
                    "is_percent": cell.is_percent,
                    "is_bold": cell.is_bold,
                    "reported_resolution": cell.reported_resolution,
                    "text": cell.text,
                    "row_span": cell.row_span,
                    "col_span": cell.col_span,
                    "is_header": cell.is_header,
                    "confidence": cell.confidence,
                    "provenance": {
                        "table_label": cell.provenance.table_label,
                        "row": cell.provenance.row,
                        "column": cell.provenance.column,
                        "raw_text": cell.provenance.raw_text,
                        "source_kind": cell.provenance.source_kind,
                        "page": cell.provenance.page,
                    },
                }
                for cell in row
            ]
            for row in table.rows
        ],
    }


def _emit(payload: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=True))
    sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mesh.ingest._pdf_worker")
    parser.add_argument("pdf_path", type=Path)
    parser.add_argument("--max-pages", type=int, required=True)
    parser.add_argument("--max-memory-mb", type=int, required=True)
    parser.add_argument("--min-text-chars", type=int, required=True)
    parser.add_argument("--extract-tables", action="store_true")
    args = parser.parse_args(argv)

    posix_capped = _apply_posix_memory_limit(args.max_memory_mb)

    try:
        reader = PdfReader(str(args.pdf_path), strict=False)
    except MemoryError:
        return _emit(
            {
                "ok": False,
                "error_kind": "memory",
                "message": "PDF parsing exceeded memory limit.",
            }
        )
    except (PdfReadError, OSError, ValueError) as exc:
        return _emit(
            {
                "ok": False,
                "error_kind": "invalid",
                "message": f"Uploaded file is not a valid readable PDF: {exc}",
            }
        )

    if reader.is_encrypted:
        return _emit(
            {
                "ok": False,
                "error_kind": "encrypted",
                "message": "Encrypted PDFs are not supported.",
            }
        )

    try:
        page_count = len(reader.pages)
    except (PdfReadError, OSError, ValueError) as exc:
        return _emit(
            {
                "ok": False,
                "error_kind": "invalid",
                "message": f"Could not read PDF page count: {exc}",
            }
        )

    if page_count < 1:
        return _emit(
            {
                "ok": False,
                "error_kind": "page_limit",
                "message": "PDF contains no pages.",
            }
        )
    if page_count > args.max_pages:
        return _emit(
            {
                "ok": False,
                "error_kind": "page_limit",
                "message": (
                    f"PDF has {page_count} pages, exceeding the limit of {args.max_pages}."
                ),
            }
        )

    raw_meta_title = ""
    try:
        metadata = reader.metadata
        if metadata is not None and metadata.title is not None:
            raw_meta_title = str(metadata.title)
    except (PdfReadError, AttributeError, ValueError):
        raw_meta_title = ""

    chunks: list[str] = []
    page_texts: list[str] = []
    first_page_text = ""
    total_chars = 0
    try:
        for idx, page in enumerate(reader.pages):
            text = page.extract_text() or ""
            page_texts.append(text)
            if idx == 0:
                first_page_text = text
            remaining = MAX_TEXT_CHARS - total_chars
            if remaining <= 0:
                continue
            piece = text[:remaining]
            chunks.append(piece)
            total_chars += len(piece)
    except MemoryError:
        return _emit(
            {
                "ok": False,
                "error_kind": "memory",
                "message": "PDF text extraction exceeded memory limit.",
            }
        )
    except (PdfReadError, OSError, ValueError) as exc:
        return _emit(
            {
                "ok": False,
                "error_kind": "invalid",
                "message": f"Failed to extract text from PDF: {exc}",
            }
        )

    full_text = "\n".join(chunks)
    non_ws_len = len("".join(full_text.split()))
    if non_ws_len < args.min_text_chars:
        return _emit(
            {
                "ok": False,
                "error_kind": "scanned",
                "message": (
                    "PDF has no selectable text layer (likely scanned). "
                    "OCR is not supported in Stage 1."
                ),
            }
        )

    serialized_tables: list[dict[str, Any]] = []
    if args.extract_tables:
        try:
            from mesh.ingest.pdf_parser import MissingDependencyError, parse_pdf_tables

            parsed_tables = parse_pdf_tables(args.pdf_path, page_texts=page_texts)
            serialized_tables = [_serialize_table(t) for t in parsed_tables]
        except MissingDependencyError as exc:
            return _emit(
                {
                    "ok": False,
                    "error_kind": "missing_dependency",
                    "message": str(exc),
                }
            )
        except MemoryError:
            return _emit(
                {
                    "ok": False,
                    "error_kind": "memory",
                    "message": "PDF table extraction exceeded memory limit.",
                }
            )

    return _emit(
        {
            "ok": True,
            "page_count": page_count,
            "raw_meta_title": raw_meta_title,
            "first_page_text": first_page_text,
            "full_text": full_text,
            "tables": serialized_tables,
            "posix_memory_capped": posix_capped,
        }
    )


if __name__ == "__main__":
    sys.exit(main())
