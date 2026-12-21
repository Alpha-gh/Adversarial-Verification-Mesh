"""PDF table extraction fallback using pdfplumber (flagged with lower confidence)."""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any

from mesh.ingest.cells import parse_cell_value
from mesh.ingest.models import (
    PDF_DEFAULT_CONFIDENCE,
    CellProvenance,
    ParsedTable,
    TableCell,
)

_CAPTION_LINE_RE = re.compile(r"^\s*(Table\s+\d+[:.\s].*)$", re.IGNORECASE)


class MissingDependencyError(ImportError):
    """Raised when an optional dependency (such as ``pdfplumber``) is not installed."""


def _load_pdfplumber() -> Any:
    try:
        return importlib.import_module("pdfplumber")
    except ImportError as exc:
        msg = (
            "PDF table fallback requires 'pdfplumber', which is not installed. "
            "Ask Member C to add 'pdfplumber>=0.11.0' to pyproject.toml dependencies."
        )
        raise MissingDependencyError(msg) from exc


def _extract_caption_for_page(page: Any, table_index: int) -> str | None:
    try:
        text = page.extract_text() or ""
    except (AttributeError, ValueError, RuntimeError):
        return None
    matches = [
        line.strip()
        for line in text.splitlines()
        if _CAPTION_LINE_RE.match(line) is not None
    ]
    if not matches:
        return None
    if table_index < len(matches):
        return matches[table_index]
    return matches[0]


def _detect_cell_bold(page: Any, bbox: tuple[float, float, float, float] | None) -> bool:
    if bbox is None:
        return False
    chars = getattr(page, "chars", None)
    if not chars:
        return False
    x0, top, x1, bottom = bbox
    matching_fonts: list[str] = []
    for ch in chars:
        cx = ch.get("x0", -1.0)
        cy = ch.get("top", -1.0)
        if x0 <= cx <= x1 and top <= cy <= bottom and str(ch.get("text", "")).strip():
            matching_fonts.append(str(ch.get("fontname", "")))
    if not matching_fonts:
        return False
    bold_count = sum(
        1 for font in matching_fonts if "bold" in font.lower() or font.endswith("-B")
    )
    return bold_count > len(matching_fonts) / 2


def parse_pdf_tables(
    pdf_path: Path,
    *,
    confidence: float = PDF_DEFAULT_CONFIDENCE,
) -> list[ParsedTable]:
    """Extract tables from a PDF using ``pdfplumber`` and flag them lower confidence.

    Every returned table and cell has ``source_kind="pdf"``, ``confidence=confidence``
    (default ``0.5`` vs LaTeX ``1.0``), and 1-indexed ``page`` provenance.
    """
    pdfplumber = _load_pdfplumber()
    path = Path(pdf_path)
    if not path.is_file():
        msg = f"PDF file not found: {path}"
        raise FileNotFoundError(msg)

    tables: list[ParsedTable] = []
    counter = 0

    with pdfplumber.open(str(path)) as pdf:
        for page_idx, page in enumerate(pdf.pages, start=1):
            found_tables = page.find_tables() if hasattr(page, "find_tables") else []
            raw_tables = page.extract_tables() or []

            for tbl_idx, raw_grid in enumerate(raw_tables):
                if not raw_grid:
                    continue
                counter += 1
                label = f"pdf_p{page_idx}_t{tbl_idx + 1}"
                caption = _extract_caption_for_page(page, tbl_idx)
                table_obj = found_tables[tbl_idx] if tbl_idx < len(found_tables) else None
                obj_rows = getattr(table_obj, "rows", None)

                max_cols = max((len(row) for row in raw_grid if row), default=0)
                if max_cols == 0:
                    continue

                parsed_rows: list[list[TableCell]] = []
                for row_idx, raw_row in enumerate(raw_grid):
                    is_header_row = row_idx == 0
                    row_obj = (
                        obj_rows[row_idx]
                        if obj_rows is not None and row_idx < len(obj_rows)
                        else None
                    )
                    cell_bboxes = getattr(row_obj, "cells", None) if row_obj is not None else None
                    row_cells: list[TableCell] = []

                    for col_idx in range(max_cols):
                        raw_val = raw_row[col_idx] if raw_row and col_idx < len(raw_row) else None
                        raw_text = "" if raw_val is None else str(raw_val).strip()
                        bbox = (
                            cell_bboxes[col_idx]
                            if cell_bboxes is not None and col_idx < len(cell_bboxes)
                            else None
                        )
                        is_bold_font = _detect_cell_bold(page, bbox)
                        parsed = parse_cell_value(raw_text, force_bold=is_bold_font)
                        provenance = CellProvenance(
                            table_label=label,
                            row=row_idx,
                            column=col_idx,
                            raw_text=raw_text,
                            source_kind="pdf",
                            page=page_idx,
                        )
                        row_cells.append(
                            TableCell(
                                value=parsed.value,
                                std=parsed.std,
                                is_percent=parsed.is_percent,
                                is_bold=parsed.is_bold,
                                reported_resolution=parsed.reported_resolution,
                                text=parsed.text,
                                provenance=provenance,
                                row_span=1,
                                col_span=1,
                                is_header=is_header_row,
                                confidence=confidence,
                            )
                        )
                    parsed_rows.append(row_cells)

                column_headers = [[cell.text for cell in parsed_rows[0]]]
                row_headers = [row[0].text if row else "" for row in parsed_rows[1:]]

                tables.append(
                    ParsedTable(
                        table_id=label,
                        label=label,
                        caption=caption,
                        column_headers=column_headers,
                        row_headers=row_headers,
                        rows=parsed_rows,
                        source_kind="pdf",
                        confidence=confidence,
                        page=page_idx,
                        source_file=path.name,
                        header_row_count=1,
                        warnings=["Extracted from PDF fallback; lower confidence than LaTeX."],
                    )
                )

    return tables
