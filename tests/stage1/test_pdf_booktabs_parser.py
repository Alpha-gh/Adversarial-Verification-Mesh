"""Offline synthetic PDF tests for horizontal-rule (booktabs) table extraction."""

from __future__ import annotations

from pathlib import Path

from mesh.ingest.pdf_parser import parse_pdf_tables


def _build_minimal_pdf(content_stream: str, *, width: int = 612, height: int = 792) -> bytes:
    """Build a valid single-page PDF with Helvetica text and vector line rules (no extra deps)."""
    stream_bytes = content_stream.encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ).encode("latin-1"),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))

    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    return bytes(buf)


def _hline(x0: float, x1: float, y_pdf: float) -> str:
    return f"0.5 w {x0:.1f} {y_pdf:.1f} m {x1:.1f} {y_pdf:.1f} l S\n"


def _text(x: float, y_pdf: float, txt: str, size: int = 9) -> str:
    escaped = txt.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"BT /F1 {size} Tf 1 0 0 1 {x:.1f} {y_pdf:.1f} Tm ({escaped}) Tj ET\n"


def test_parse_two_side_by_side_booktabs_tables_without_vertical_rules(tmp_path: Path) -> None:
    stream = ""
    # Left column: Table1 (no space after Table) — dataset stats, horizontal rules only.
    stream += _text(50, 625, "Table1.Synthetic dataset sizes.")
    stream += _hline(50, 260, 610)
    stream += _text(55, 596, "Dataset")
    stream += _text(135, 596, "Nodes")
    stream += _text(200, 596, "Edges")
    stream += _hline(50, 260, 590)
    stream += _text(55, 575, "Alpha")
    stream += _text(135, 575, "100")
    stream += _text(200, 575, "400")
    stream += _text(55, 558, "Beta")
    stream += _text(135, 558, "250")
    stream += _text(200, 558, "900")
    stream += _hline(50, 260, 550)

    # Right column: Table 2 — accuracy metrics, horizontal rules only, blank top-left header.
    stream += _text(320, 625, "Table 2. Synthetic accuracy (%).")
    stream += _hline(320, 540, 610)
    stream += _text(390, 596, "Alpha")
    stream += _text(445, 596, "Beta")
    stream += _text(495, 596, "Gamma")
    stream += _hline(320, 540, 590)
    stream += _text(325, 575, "Base")
    stream += _text(390, 575, "75.2")
    stream += _text(445, 575, "68.4")
    stream += _text(495, 575, "80.1")
    stream += _text(325, 558, "Ours")
    stream += _text(390, 558, "81.0")
    stream += _text(445, 558, "71.9")
    stream += _text(495, 558, "78.9")
    stream += _hline(320, 540, 550)

    pdf_path = tmp_path / "synthetic_booktabs.pdf"
    pdf_path.write_bytes(_build_minimal_pdf(stream))

    tables = parse_pdf_tables(pdf_path)
    assert len(tables) == 2

    left, right = tables
    # Captions stay isolated to their own column.
    assert left.caption is not None and "Table1." in left.caption
    assert "Table 2" not in left.caption
    assert right.caption is not None and "Table 2." in right.caption
    assert "Table1" not in right.caption

    # Right table headers and numeric cells match.
    assert right.column_headers == [["", "Alpha", "Beta", "Gamma"]]
    assert right.row_headers == ["Base", "Ours"]
    ours_row = right.rows[2]
    assert [c.text for c in ours_row] == ["Ours", "81.0", "71.9", "78.9"]
    assert [c.value for c in ours_row[1:]] == [81.0, 71.9, 78.9]
    assert all(c.confidence == 0.5 for c in ours_row)
    assert all(c.provenance.source_kind == "pdf" for c in ours_row)
