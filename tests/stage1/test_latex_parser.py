"""Tests for the pure-Python LaTeX table parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from mesh.ingest import parse_latex_tables

FIXTURE_PATH = Path(__file__).parent / "data" / "sample_paper.tex"


def test_parses_sample_paper_ignoring_comments() -> None:
    source = FIXTURE_PATH.read_text(encoding="utf-8")
    tables = parse_latex_tables(source, source_file="sample_paper.tex")
    assert [t.label for t in tables] == ["tab:main", "tab:ablation"]


def test_main_table_headers_spans_bold_and_provenance() -> None:
    source = FIXTURE_PATH.read_text(encoding="utf-8")
    table = parse_latex_tables(source, source_file="sample_paper.tex")[0]

    assert table.label == "tab:main"
    assert table.caption == "Main benchmark results on ImageNet and CIFAR-10."
    assert table.source_kind == "latex"
    assert table.confidence == pytest.approx(1.0)
    assert table.header_row_count == 2

    # Multi-row and multi-column headers expanded into rectangular grid
    assert table.column_headers == [
        ["Model", "ImageNet", "ImageNet", "CIFAR-10", "CIFAR-10"],
        ["Model", "Acc (%)", "F1", "Acc", "Latency (ms)"],
    ]
    assert table.rows[0][1].col_span == 2
    assert table.rows[0][3].col_span == 2
    assert table.rows[0][0].row_span == 2

    # Row headers propagate multirow model name
    assert table.row_headers == ["Baseline", "MeshNet", "MeshNet"]

    # Check Baseline row: percent keeps printed value & trailing-zero resolution
    baseline_acc = table.rows[2][1]
    assert baseline_acc.value == pytest.approx(84.5)
    assert baseline_acc.is_percent is True
    assert baseline_acc.reported_resolution == pytest.approx(0.01)
    assert baseline_acc.provenance.table_label == "tab:main"
    assert baseline_acc.provenance.row == 2
    assert baseline_acc.provenance.column == 1
    assert baseline_acc.provenance.raw_text == r"84.50\%"

    # Check integer resolution
    baseline_latency = table.rows[2][4]
    assert baseline_latency.value == pytest.approx(42.0)
    assert baseline_latency.reported_resolution == pytest.approx(1.0)

    # Check MeshNet row 2: bold + pm + provenance
    mesh_acc = table.rows[4][1]
    assert mesh_acc.value == pytest.approx(91.2)
    assert mesh_acc.std == pytest.approx(0.3)
    assert mesh_acc.is_bold is True
    assert mesh_acc.reported_resolution == pytest.approx(0.1)
    assert mesh_acc.provenance.table_label == "tab:main"
    assert mesh_acc.provenance.row == 4
    assert mesh_acc.provenance.column == 1
    assert mesh_acc.provenance.raw_text == r"\textbf{91.2 $\pm$ 0.3}"

    # Check superscript noise stripped and missing dash parsed as None
    assert table.rows[4][3].value == pytest.approx(92.4)
    assert table.rows[4][4].value is None


def test_ablation_tabularx_and_makecell() -> None:
    source = FIXTURE_PATH.read_text(encoding="utf-8")
    table = parse_latex_tables(source)[1]

    assert table.label == "tab:ablation"
    assert table.column_headers == [["Variant Name", "Error Rate", "Delta"]]
    assert table.row_headers == ["No Norm", "Full Model"]
    assert table.rows[1][1].value == pytest.approx(0.005)
    assert table.rows[1][1].reported_resolution == pytest.approx(0.001)
    assert table.rows[1][2].value is None
    assert table.rows[2][1].value == pytest.approx(0.0125)
    assert table.rows[2][1].reported_resolution == pytest.approx(0.0001)
    assert table.rows[2][2].value == pytest.approx(-0.02)
