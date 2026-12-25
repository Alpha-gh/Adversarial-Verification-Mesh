"""Tests for the pdfplumber PDF table extraction fallback."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mesh.ingest import MissingDependencyError, parse_pdf_tables

PDF_FIXTURE = Path(__file__).parent / "data" / "sample_table.pdf"


class _FakeTableObj:
    def __init__(self, rows: list[list[tuple[float, float, float, float] | None]]) -> None:
        self.rows = [SimpleNamespace(cells=cells) for cells in rows]


class _FakePage:
    def __init__(self) -> None:
        self.chars = [
            {"x0": 185.0, "top": 635.0, "text": "9", "fontname": "Helvetica-Bold"},
            {"x0": 190.0, "top": 635.0, "text": "1", "fontname": "Helvetica-Bold"},
        ]

    def extract_text(self) -> str:
        return "Table 1: Sample benchmark results.\nModel Acc F1"

    def find_tables(self) -> list[_FakeTableObj]:
        return [
            _FakeTableObj(
                [
                    [(72, 675, 172, 700), (172, 675, 272, 700), (272, 675, 372, 700)],
                    [(72, 650, 172, 675), (172, 650, 272, 675), (272, 650, 372, 675)],
                    [(72, 625, 172, 650), (172, 625, 272, 650), (272, 625, 372, 650)],
                ]
            )
        ]

    def extract_tables(self) -> list[list[list[str]]]:
        return [
            [
                ["Model", "Acc", "F1"],
                ["Baseline", "84.50%", "0.84"],
                ["MeshNet", "91.2", "0.912"],
            ]
        ]


class _FakePdfContext:
    def __init__(self) -> None:
        self.pages = [_FakePage()]

    def __enter__(self) -> _FakePdfContext:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_pdf_parser_with_stub_flags_lower_confidence(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_module = SimpleNamespace(open=lambda _path: _FakePdfContext())
    real_import = importlib.import_module

    def fake_import_module(name: str, package: str | None = None) -> Any:
        if name == "pdfplumber":
            return fake_module
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import_module)

    tables = parse_pdf_tables(PDF_FIXTURE)
    assert len(tables) == 1
    table = tables[0]
    assert table.source_kind == "pdf"
    assert table.confidence < 1.0
    assert table.page == 1
    assert table.caption == "Table 1: Sample benchmark results."
    assert table.column_headers == [["Model", "Acc", "F1"]]
    assert table.row_headers == ["Baseline", "MeshNet"]

    baseline_acc = table.rows[1][1]
    assert baseline_acc.value == pytest.approx(84.5)
    assert baseline_acc.is_percent is True
    assert baseline_acc.reported_resolution == pytest.approx(0.01)
    assert baseline_acc.confidence < 1.0
    assert baseline_acc.provenance.source_kind == "pdf"
    assert baseline_acc.provenance.page == 1

    mesh_acc = table.rows[2][1]
    assert mesh_acc.value == pytest.approx(91.2)
    assert mesh_acc.is_bold is True
    assert mesh_acc.reported_resolution == pytest.approx(0.1)


def test_missing_pdfplumber_raises_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def fail_import_module(name: str, package: str | None = None) -> Any:
        if name == "pdfplumber":
            raise ImportError("No module named 'pdfplumber'")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fail_import_module)

    with pytest.raises(MissingDependencyError, match="pdfplumber"):
        parse_pdf_tables(PDF_FIXTURE)


def test_pdf_parser_with_real_fixture() -> None:
    tables = parse_pdf_tables(PDF_FIXTURE)
    assert len(tables) == 1
    table = tables[0]
    assert table.source_kind == "pdf"
    assert table.confidence < 1.0
    assert table.page == 1
    assert table.rows[2][1].value == pytest.approx(91.2)
    assert table.rows[2][1].reported_resolution == pytest.approx(0.1)


def test_pdf_parser_skips_non_table_pages_and_scans_candidate_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class _ProsePage:
        def extract_text(self) -> str:
            return "Introduction\nThis figure illustrates vector graphics without any table."

        def find_tables(self) -> list[Any]:
            calls.append("prose_find_tables")
            raise AssertionError("find_tables must not run on non-table prose/figure pages")

        def extract_tables(self) -> list[Any]:
            calls.append("prose_extract_tables")
            raise AssertionError("extract_tables must not run on non-table prose/figure pages")

    class _TabularPage:
        def extract_text(self) -> str:
            return "Model A 81.0 72.5\nModel B 85.2 79.1\n"

        def find_tables(self) -> list[_FakeTableObj]:
            calls.append("tabular_find_tables")
            return []

        def extract_tables(self) -> list[list[list[str]]]:
            calls.append("tabular_extract_tables")
            return [[["Model", "Acc", "F1"], ["Model A", "81.0", "72.5"]]]

    class _CaptionPage(_FakePage):
        def find_tables(self) -> list[_FakeTableObj]:
            calls.append("caption_find_tables")
            return super().find_tables()

        def extract_tables(self) -> list[list[list[str]]]:
            calls.append("caption_extract_tables")
            return super().extract_tables()

    class _MultiPagePdf:
        def __init__(self) -> None:
            self.pages = [_ProsePage(), _TabularPage(), _CaptionPage()]

        def __enter__(self) -> _MultiPagePdf:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    fake_module = SimpleNamespace(open=lambda _path: _MultiPagePdf())
    real_import = importlib.import_module

    def fake_import_module(name: str, package: str | None = None) -> Any:
        if name == "pdfplumber":
            return fake_module
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import_module)

    tables = parse_pdf_tables(PDF_FIXTURE)
    assert len(tables) == 2
    assert [t.page for t in tables] == [2, 3]
    assert calls == [
        "tabular_find_tables",
        "tabular_extract_tables",
        "caption_find_tables",
        "caption_extract_tables",
    ]

    # When pre-extracted page_texts are supplied, page 1 is skipped even without extract_text.
    calls.clear()
    tables_pre = parse_pdf_tables(
        PDF_FIXTURE,
        page_texts=[
            "Just prose and vector curves.",
            "Row1 1.0 2.0\nRow2 3.0 4.0",
            "Table 1: Benchmark summary.",
        ],
    )
    assert [t.page for t in tables_pre] == [2, 3]
    assert calls == [
        "tabular_find_tables",
        "tabular_extract_tables",
        "caption_find_tables",
        "caption_extract_tables",
    ]
