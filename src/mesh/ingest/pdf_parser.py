"""PDF table extraction fallback using pdfplumber (flagged with lower confidence)."""

from __future__ import annotations

import importlib
import itertools
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mesh.ingest.cells import parse_cell_value
from mesh.ingest.models import (
    PDF_DEFAULT_CONFIDENCE,
    CellProvenance,
    ParsedTable,
    TableCell,
)

_CAPTION_LINE_RE = re.compile(r"^\s*(Table\s*\d+[:.\s].*)$", re.IGNORECASE)
_TABLE_CAPTION_ANY_RE = re.compile(r"\btable\s*\d+[:.\s]", re.IGNORECASE)
_NUMERIC_TOKEN_RE = re.compile(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?%?")
_TABULAR_MIN_NUMERIC_TOKENS_PER_LINE = 2
_TABULAR_MIN_NUMERIC_LINES = 2
_BOOKTABS_RULE_MIN_WIDTH = 80.0
_BOOKTABS_RULE_MAX_THICKNESS = 1.5
_BOOKTABS_X_ALIGN_TOL = 8.0
_BOOKTABS_MIN_RULES = 3
_BOOKTABS_MIN_HEIGHT = 18.0
_BOOKTABS_CAPTION_SEARCH_HEIGHT = 65.0
_BOOKTABS_COL_GAP_MIN = 3.0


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


def _page_may_contain_table(page_text: str) -> bool:
    """Return True if a page's text mentions a table caption or looks tabular."""
    if not page_text:
        return False
    if _TABLE_CAPTION_ANY_RE.search(page_text) is not None:
        return True
    numeric_rows = 0
    for line in page_text.splitlines():
        if len(_NUMERIC_TOKEN_RE.findall(line)) >= _TABULAR_MIN_NUMERIC_TOKENS_PER_LINE:
            numeric_rows += 1
            if numeric_rows >= _TABULAR_MIN_NUMERIC_LINES:
                return True
    return False


def _extract_caption_for_page(
    page: Any,
    table_index: int,
    *,
    page_text: str | None = None,
) -> str | None:
    if page_text is None:
        try:
            text = page.extract_text() or ""
        except (AttributeError, ValueError, RuntimeError):
            return None
    else:
        text = page_text
    matches = [
        line.strip() for line in text.splitlines() if _CAPTION_LINE_RE.match(line) is not None
    ]
    if not matches:
        return None
    if table_index < len(matches):
        return matches[table_index]
    return matches[0]


def _extract_caption_above_bbox(
    page: Any,
    bbox: tuple[float, float, float, float],
) -> str | None:
    """Extract the caption directly above a table bbox without bleeding into neighbor columns."""
    x0, top, x1, _bottom = bbox
    crop_box = (
        max(0.0, x0 - 10.0),
        max(0.0, top - _BOOKTABS_CAPTION_SEARCH_HEIGHT),
        min(float(page.width), x1 + 10.0),
        max(0.0, top),
    )
    if crop_box[3] <= crop_box[1] or crop_box[2] <= crop_box[0]:
        return None
    try:
        text = page.crop(crop_box).extract_text() or ""
    except (AttributeError, ValueError, RuntimeError):
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for idx in range(len(lines) - 1, -1, -1):
        if _CAPTION_LINE_RE.match(lines[idx]) is not None:
            return " ".join(lines[idx:])
    return None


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
    bold_count = sum(1 for font in matching_fonts if "bold" in font.lower() or font.endswith("-B"))
    return bold_count > len(matching_fonts) / 2


def _bbox_overlap_ratio(
    box_a: tuple[float, float, float, float],
    box_b: tuple[float, float, float, float],
) -> float:
    ax0, ay0, ax1, ay1 = box_a
    bx0, by0, bx1, by1 = box_b
    ix0 = max(ax0, bx0)
    iy0 = max(ay0, by0)
    ix1 = min(ax1, bx1)
    iy1 = min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1e-6, (ax1 - ax0) * (ay1 - ay0))
    area_b = max(1e-6, (bx1 - bx0) * (by1 - by0))
    return inter / min(area_a, area_b)


def _find_horizontal_rule_bands(
    page: Any,
) -> list[tuple[tuple[float, float, float, float], list[float]]]:
    """Group aligned horizontal rules (booktabs style) into candidate table bands."""
    edges = getattr(page, "edges", None) or []
    rules: list[tuple[float, float, float]] = []
    seen: set[tuple[float, float, float]] = set()
    for edge in edges:
        try:
            top = float(edge["top"])
            bottom = float(edge["bottom"])
            x0 = float(edge["x0"])
            x1 = float(edge["x1"])
        except (KeyError, TypeError, ValueError):
            continue
        if abs(bottom - top) > _BOOKTABS_RULE_MAX_THICKNESS:
            continue
        if x1 - x0 < _BOOKTABS_RULE_MIN_WIDTH:
            continue
        key = (round(top, 1), round(x0, 1), round(x1, 1))
        if key in seen:
            continue
        seen.add(key)
        rules.append((top, x0, x1))

    if not rules:
        return []

    # Cluster rules sharing aligned [x0, x1] spans.
    clusters: list[list[tuple[float, float, float]]] = []
    for rule in sorted(rules, key=lambda r: (r[1], r[2], r[0])):
        _y, x0, x1 = rule
        placed = False
        for cluster in clusters:
            ref_x0 = sum(item[1] for item in cluster) / len(cluster)
            ref_x1 = sum(item[2] for item in cluster) / len(cluster)
            if (
                abs(x0 - ref_x0) <= _BOOKTABS_X_ALIGN_TOL
                and abs(x1 - ref_x1) <= _BOOKTABS_X_ALIGN_TOL
            ):
                cluster.append(rule)
                placed = True
                break
        if not placed:
            clusters.append([rule])

    bands: list[tuple[tuple[float, float, float, float], list[float]]] = []
    for cluster in clusters:
        cluster.sort(key=lambda r: r[0])
        # Deduplicate nearly identical y positions inside the same x-span.
        deduped: list[tuple[float, float, float]] = []
        for rule in cluster:
            if deduped and abs(rule[0] - deduped[-1][0]) < 2.0:
                continue
            deduped.append(rule)

        if len(deduped) < _BOOKTABS_MIN_RULES:
            continue

        x0 = min(item[1] for item in deduped)
        x1 = max(item[2] for item in deduped)

        # Split cluster if a Table caption line appears between consecutive rules.
        sub_bands: list[list[tuple[float, float, float]]] = [[deduped[0]]]
        for prev_rule, curr_rule in itertools.pairwise(deduped):
            gap_box = (
                max(0.0, x0 - 6.0),
                prev_rule[0] + 1.0,
                min(float(page.width), x1 + 6.0),
                max(prev_rule[0] + 1.0, curr_rule[0] - 1.0),
            )
            has_caption_break = False
            if gap_box[3] - gap_box[1] >= 12.0:
                try:
                    gap_text = page.crop(gap_box).extract_text() or ""
                except (AttributeError, ValueError, RuntimeError):
                    gap_text = ""
                has_caption_break = any(
                    _CAPTION_LINE_RE.match(line) is not None for line in gap_text.splitlines()
                )
            if has_caption_break:
                sub_bands.append([curr_rule])
            else:
                sub_bands[-1].append(curr_rule)

        for sb in sub_bands:
            if len(sb) < _BOOKTABS_MIN_RULES:
                continue
            top_y = sb[0][0]
            bot_y = sb[-1][0]
            if bot_y - top_y < _BOOKTABS_MIN_HEIGHT:
                continue
            band_box = (min(r[1] for r in sb), top_y, max(r[2] for r in sb), bot_y)
            bands.append((band_box, [r[0] for r in sb]))

    bands.sort(key=lambda b: (round(b[0][1], 1), round(b[0][0], 1)))
    return bands


def _group_words_into_rows(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (float(w["top"]), float(w["x0"])))
    rows: list[list[dict[str, Any]]] = []
    for word in ordered:
        w_mid = (float(word["top"]) + float(word["bottom"])) / 2.0
        if rows:
            ref_mid = sum(
                (float(item["top"]) + float(item["bottom"])) / 2.0 for item in rows[-1]
            ) / len(rows[-1])
            ref_h = max(float(item["bottom"]) - float(item["top"]) for item in rows[-1])
            if abs(w_mid - ref_mid) <= max(3.0, ref_h * 0.55):
                rows[-1].append(word)
                continue
        rows.append([word])
    for row in rows:
        row.sort(key=lambda w: float(w["x0"]))
    return rows


def _infer_column_boundaries(
    rows: list[list[dict[str, Any]]],
    x0_bound: float,
    x1_bound: float,
) -> list[float]:
    """Infer column split x-positions from vertical whitespace gutters across multi-word rows."""
    # Prefer rows containing at least one digit so prose section headers
    # (e.g. "Our experiments:") do not bridge the gutter after the row-label column.
    rows_with_digits = [
        row
        for row in rows
        if len(row) >= 2 and any(any(ch.isdigit() for ch in str(w["text"])) for w in row)
    ]
    sample_rows = (
        rows_with_digits if len(rows_with_digits) >= 2 else [r for r in rows if len(r) >= 2]
    )
    if not sample_rows:
        return []

    width_px = max(1, round(x1_bound - x0_bound) + 1)
    occupancy = [0] * width_px
    for row in sample_rows:
        row_mask = [False] * width_px
        for word in row:
            start = max(0, round(float(word["x0"]) - x0_bound))
            end = min(width_px, round(float(word["x1"]) - x0_bound))
            for px in range(start, max(start + 1, end)):
                if px < width_px:
                    row_mask[px] = True
        for px, hit in enumerate(row_mask):
            if hit:
                occupancy[px] += 1

    # A gutter pixel is empty (0 hits) across all sampled rows, or at least >= 90% clear.
    n_rows = len(sample_rows)
    max_allowed = 0 if n_rows <= 4 else max(0, int(n_rows * 0.1))

    # Trim outer margins before searching for internal gutters.
    occupied_indices = [px for px, count in enumerate(occupancy) if count > max_allowed]
    if not occupied_indices:
        return []
    first_px = occupied_indices[0]
    last_px = occupied_indices[-1]

    splits: list[float] = []
    px = first_px
    while px <= last_px:
        if occupancy[px] <= max_allowed:
            gap_start = px
            while px <= last_px and occupancy[px] <= max_allowed:
                px += 1
            gap_end = px - 1
            if (gap_end - gap_start + 1) >= _BOOKTABS_COL_GAP_MIN:
                splits.append(x0_bound + (gap_start + gap_end) / 2.0)
        else:
            px += 1
    return splits


def _extract_booktabs_grid(
    page: Any,
    bbox: tuple[float, float, float, float],
    rule_ys: list[float],
) -> tuple[list[list[str]], list[list[tuple[float, float, float, float] | None]], int] | None:
    """Extract a booktabs table grid and bboxes using horizontal rules + gutter projection."""
    x0, top_y, x1, bot_y = bbox
    crop_box = (
        max(0.0, x0 - 4.0),
        max(0.0, top_y + 0.5),
        min(float(page.width), x1 + 4.0),
        min(float(page.height), bot_y - 0.5),
    )
    if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
        return None
    cropped = page.crop(crop_box)
    try:
        raw_words = cropped.extract_words(x_tolerance=2.0, y_tolerance=2.0, keep_blank_chars=False)
    except (AttributeError, ValueError, RuntimeError):
        return None
    # Keep only words whose vertical center lies strictly between toprule and bottomrule.
    words = [w for w in raw_words if top_y <= (float(w["top"]) + float(w["bottom"])) / 2.0 <= bot_y]
    if not words:
        return None

    word_rows = _group_words_into_rows(words)
    if len(word_rows) < 2:
        return None

    # Determine header rows as those above the second horizontal rule (midrule).
    header_cutoff = rule_ys[1] if len(rule_ys) >= 2 else top_y
    header_word_rows = [
        r
        for r in word_rows
        if (sum(float(w["top"]) + float(w["bottom"]) for w in r) / (2.0 * len(r))) < header_cutoff
    ]
    body_word_rows = [r for r in word_rows if r not in header_word_rows]
    if not body_word_rows:
        return None

    header_row_count = max(1, len(header_word_rows)) if header_word_rows else 1
    # Infer column splits from body rows first (avoiding multi-word header spans bridging gaps).
    col_splits = _infer_column_boundaries(body_word_rows, crop_box[0], crop_box[2])
    if not col_splits:
        col_splits = _infer_column_boundaries(word_rows, crop_box[0], crop_box[2])
    if not col_splits:
        return None

    n_cols = len(col_splits) + 1
    grid: list[list[str]] = []
    bboxes: list[list[tuple[float, float, float, float] | None]] = []

    for row in word_rows:
        buckets: list[list[dict[str, Any]]] = [[] for _ in range(n_cols)]
        for word in row:
            w_mid = (float(word["x0"]) + float(word["x1"])) / 2.0
            col_idx = 0
            for split_x in col_splits:
                if w_mid > split_x:
                    col_idx += 1
            buckets[col_idx].append(word)

        row_texts: list[str] = []
        row_bboxes: list[tuple[float, float, float, float] | None] = []
        for bucket in buckets:
            if not bucket:
                row_texts.append("")
                row_bboxes.append(None)
                continue
            row_texts.append(" ".join(str(w["text"]).strip() for w in bucket).strip())
            row_bboxes.append(
                (
                    min(float(w["x0"]) for w in bucket),
                    min(float(w["top"]) for w in bucket),
                    max(float(w["x1"]) for w in bucket),
                    max(float(w["bottom"]) for w in bucket),
                )
            )
        if any(row_texts):
            grid.append(row_texts)
            bboxes.append(row_bboxes)

    if len(grid) < 2 or n_cols < 2:
        return None
    # Guard against vector plots leaking through as fake booktabs grids: require >= 1 numeric cell.
    has_numeric = any(
        parse_cell_value(cell).value is not None
        for row in grid[header_row_count:]
        for cell in row
        if cell
    )
    if not has_numeric:
        return None

    return grid, bboxes, min(header_row_count, len(grid) - 1)


def _build_parsed_table(
    *,
    page: Any,
    page_idx: int,
    label: str,
    caption: str | None,
    raw_grid: list[list[str | None]],
    cell_bboxes_grid: list[list[tuple[float, float, float, float] | None]] | None,
    header_row_count: int,
    source_file: str,
    confidence: float,
    warnings: list[str],
) -> ParsedTable | None:
    max_cols = max((len(row) for row in raw_grid if row), default=0)
    if max_cols == 0:
        return None

    parsed_rows: list[list[TableCell]] = []
    for row_idx, raw_row in enumerate(raw_grid):
        is_header_row = row_idx < header_row_count
        row_bboxes = (
            cell_bboxes_grid[row_idx]
            if cell_bboxes_grid is not None and row_idx < len(cell_bboxes_grid)
            else None
        )
        row_cells: list[TableCell] = []

        for col_idx in range(max_cols):
            raw_val = raw_row[col_idx] if raw_row and col_idx < len(raw_row) else None
            raw_text = "" if raw_val is None else str(raw_val).strip()
            bbox = (
                row_bboxes[col_idx]
                if row_bboxes is not None and col_idx < len(row_bboxes)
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

    column_headers = [[cell.text for cell in row] for row in parsed_rows[:header_row_count]]
    row_headers = [row[0].text if row else "" for row in parsed_rows[header_row_count:]]

    return ParsedTable(
        table_id=label,
        label=label,
        caption=caption,
        column_headers=column_headers,
        row_headers=row_headers,
        rows=parsed_rows,
        source_kind="pdf",
        confidence=confidence,
        page=page_idx,
        source_file=source_file,
        header_row_count=header_row_count,
        warnings=warnings,
    )


def parse_pdf_tables(
    pdf_path: Path,
    *,
    confidence: float = PDF_DEFAULT_CONFIDENCE,
    page_texts: Sequence[str] | None = None,
) -> list[ParsedTable]:
    """Extract tables from a PDF using ``pdfplumber`` and flag them lower confidence.

    Supports both full ruled grids and horizontal-rule (``booktabs``) tables with no
    vertical column lines. Table detection runs only on pages whose text contains a
    table caption (e.g. ``Table 1``) or looks tabular (multiple lines with numeric
    columns), avoiding expensive vector-graphics scans on prose/figure pages. Every
    returned table and cell has ``source_kind="pdf"``, ``confidence=confidence``
    (default ``0.5`` vs LaTeX ``1.0``), and 1-indexed ``page`` provenance.
    """
    pdfplumber = _load_pdfplumber()
    path = Path(pdf_path)
    if not path.is_file():
        msg = f"PDF file not found: {path}"
        raise FileNotFoundError(msg)

    tables: list[ParsedTable] = []

    with pdfplumber.open(str(path)) as pdf:
        for page_idx, page in enumerate(pdf.pages, start=1):
            if page_texts is not None and page_idx - 1 < len(page_texts):
                candidate_text = page_texts[page_idx - 1]
            else:
                try:
                    candidate_text = page.extract_text() or ""
                except (AttributeError, ValueError, RuntimeError):
                    candidate_text = ""

            if not _page_may_contain_table(candidate_text):
                continue

            found_tables = page.find_tables() if hasattr(page, "find_tables") else []
            raw_tables = page.extract_tables() or []
            page_table_idx = 0
            ruled_bboxes: list[tuple[float, float, float, float]] = []

            for tbl_idx, raw_grid in enumerate(raw_tables):
                if not raw_grid:
                    continue
                page_table_idx += 1
                label = f"pdf_p{page_idx}_t{page_table_idx}"
                caption = _extract_caption_for_page(page, tbl_idx, page_text=candidate_text)
                table_obj = found_tables[tbl_idx] if tbl_idx < len(found_tables) else None
                obj_bbox = getattr(table_obj, "bbox", None)
                if obj_bbox is not None and len(obj_bbox) == 4:
                    ruled_bboxes.append(tuple(float(v) for v in obj_bbox))  # type: ignore[arg-type]
                obj_rows = getattr(table_obj, "rows", None)
                cell_bboxes_grid = (
                    [list(getattr(r, "cells", None) or []) for r in obj_rows]
                    if obj_rows is not None
                    else None
                )
                parsed_tbl = _build_parsed_table(
                    page=page,
                    page_idx=page_idx,
                    label=label,
                    caption=caption,
                    raw_grid=raw_grid,
                    cell_bboxes_grid=cell_bboxes_grid,
                    header_row_count=1,
                    source_file=path.name,
                    confidence=confidence,
                    warnings=["Extracted from PDF fallback; lower confidence than LaTeX."],
                )
                if parsed_tbl is not None:
                    tables.append(parsed_tbl)

            # Fallback pass for horizontal-rule (booktabs) tables without vertical lines.
            for band_box, rule_ys in _find_horizontal_rule_bands(page):
                if any(_bbox_overlap_ratio(band_box, rb) > 0.5 for rb in ruled_bboxes):
                    continue
                extracted = _extract_booktabs_grid(page, band_box, rule_ys)
                if extracted is None:
                    continue
                grid, bboxes, header_row_count = extracted
                page_table_idx += 1
                label = f"pdf_p{page_idx}_t{page_table_idx}"
                caption = _extract_caption_above_bbox(page, band_box)
                parsed_tbl = _build_parsed_table(
                    page=page,
                    page_idx=page_idx,
                    label=label,
                    caption=caption,
                    raw_grid=[list(r) for r in grid],
                    cell_bboxes_grid=bboxes,
                    header_row_count=header_row_count,
                    source_file=path.name,
                    confidence=confidence,
                    warnings=[
                        "Extracted from horizontal-rule PDF table fallback; "
                        "lower confidence than LaTeX."
                    ],
                )
                if parsed_tbl is not None:
                    tables.append(parsed_tbl)

    return tables
