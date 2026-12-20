"""Tests for the pdfplumber PDF table extraction fallback."""

from __future__ import annotations

import importlib
import importlib.util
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


@pytest.mark.skipif(
    importlib.util.find_spec("pdfplumber") is None,
    reason="pdfplumber is not installed; Member C must add pdfplumber>=0.11.0 to pyproject.toml",
)
def test_pdf_parser_with_real_fixture() -> None:
    tables = parse_pdf_tables(PDF_FIXTURE)
    assert len(tables) == 1
    table = tables[0]
    assert table.source_kind == "pdf"
    assert table.confidence < 1.0
    assert table.page == 1
    assert table.rows[2][1].value == pytest.approx(91.2)
    assert table.rows[2][1].reported_resolution == pytest.approx(0.1)
