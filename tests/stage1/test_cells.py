"""Tests for LaTeX/PDF cell cleaning, value parsing, and resolution detection."""

from __future__ import annotations

import pytest

from mesh.ingest import detect_resolution, parse_cell_value


def test_bold_plus_minus_example_from_spec() -> None:
    raw = r"\textbf{91.2 $\pm$ 0.3}"
    cell = parse_cell_value(raw)
    assert cell.value == pytest.approx(91.2)
    assert cell.std == pytest.approx(0.3)
    assert cell.is_bold is True
    assert cell.is_percent is False
    assert cell.reported_resolution == pytest.approx(0.1)
    assert cell.raw_text == raw


def test_percent_keeps_printed_value() -> None:
    raw = r"91.2\%"
    cell = parse_cell_value(raw)
    assert cell.value == pytest.approx(91.2)
    assert cell.is_percent is True
    assert cell.reported_resolution == pytest.approx(0.1)
    assert cell.raw_text == raw


def test_percent_with_trailing_zero_and_citation_noise() -> None:
    raw = r"84.50\%~\cite{foo2024}"
    cell = parse_cell_value(raw)
    assert cell.value == pytest.approx(84.5)
    assert cell.is_percent is True
    assert cell.reported_resolution == pytest.approx(0.01)


def test_unicode_minus_and_superscript_noise() -> None:
    cell = parse_cell_value("\u221212.34\\textsuperscript{$\\dagger$}")
    assert cell.value == pytest.approx(-12.34)
    assert cell.reported_resolution == pytest.approx(0.01)


def test_bold_font_switch_and_bf() -> None:
    cell = parse_cell_value(r"{\bf 0.875} $\pm$ 0.010")
    assert cell.value == pytest.approx(0.875)
    assert cell.std == pytest.approx(0.01)
    assert cell.is_bold is True
    assert cell.reported_resolution == pytest.approx(0.001)


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("91.2", 0.1),
        ("91.20", 0.01),
        ("91", 1.0),
        ("0.005", 0.001),
        ("1.25e-2", 0.0001),
        ("1,234.5", 0.1),
        ("-0.500", 0.001),
        ("", None),
        ("N/A", None),
    ],
)
def test_detect_resolution(token: str, expected: float | None) -> None:
    result = detect_resolution(token)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)


@pytest.mark.parametrize("raw", ["--", "—", "N/A", "MeshNet", ""])
def test_non_numeric_cells(raw: str) -> None:
    cell = parse_cell_value(raw)
    assert cell.value is None
    assert cell.reported_resolution is None
    assert cell.raw_text == raw
