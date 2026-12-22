# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Unit and Hypothesis property tests for percent vs. fraction unit normaliser."""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mesh.judge.units import convert_unit, normalise_to_reported_scale


def test_normalise_percent_vs_fraction_unambiguous() -> None:
    to_fraction = normalise_to_reported_scale(measured=86.4, reported=0.864)
    assert not to_fraction.ambiguous
    assert to_fraction.value == pytest.approx(0.864)
    assert to_fraction.scale_factor == pytest.approx(0.01)
    assert to_fraction.reported_scale == "fraction"
    assert to_fraction.measured_scale == "percent"

    to_percent = normalise_to_reported_scale(measured=0.864, reported=86.4)
    assert not to_percent.ambiguous
    assert to_percent.value == pytest.approx(86.4)
    assert to_percent.scale_factor == pytest.approx(100.0)
    assert to_percent.reported_scale == "percent"
    assert to_percent.measured_scale == "fraction"


def test_normalise_same_scale_passthrough() -> None:
    frac = normalise_to_reported_scale(measured=0.864, reported=0.912)
    assert not frac.ambiguous
    assert frac.value == pytest.approx(0.864)
    assert frac.scale_factor == 1.0

    pct = normalise_to_reported_scale(measured=86.4, reported=91.2)
    assert not pct.ambiguous
    assert pct.value == pytest.approx(86.4)
    assert pct.scale_factor == 1.0


def test_normalise_zero_measured_to_percent_reported() -> None:
    res = normalise_to_reported_scale(measured=0.0, reported=50.0)
    assert not res.ambiguous
    assert res.value == 0.0
    assert res.scale_factor == 100.0


@pytest.mark.parametrize(
    ("measured", "reported"),
    [
        (50.0, 0.0),
        (0.5, 0.0),
        (-0.1, 0.5),
        (0.5, -1.0),
        (105.0, 0.9),
        (0.9, 105.0),
        (0.00864, 0.864),
        (0.864, 0.00864),
        (0.01, 1.0),
        (float("nan"), 0.5),
        (0.5, float("inf")),
    ],
)
def test_normalise_ambiguous_cases_do_not_convert(
    measured: float, reported: float
) -> None:
    res = normalise_to_reported_scale(measured=measured, reported=reported)
    assert res.ambiguous is True
    assert res.scale_factor == 1.0
    if math.isnan(measured):
        assert math.isnan(res.value)
    else:
        assert res.value == measured


def test_explicit_units_override_auto_inference() -> None:
    res = normalise_to_reported_scale(
        measured=0.5,
        reported=0.005,
        reported_unit="fraction",
        measured_unit="percent",
    )
    assert not res.ambiguous
    assert res.value == pytest.approx(0.005)
    assert res.scale_factor == pytest.approx(0.01)


@given(x=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False))
def test_hypothesis_unit_roundtrip_fraction_percent_fraction(x: float) -> None:
    pct = convert_unit(x, "fraction", "percent")
    back = convert_unit(pct, "percent", "fraction")
    assert math.isclose(back, x, rel_tol=1e-12, abs_tol=1e-15)


@given(
    x=st.floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False)
)
def test_hypothesis_unit_roundtrip_percent_fraction_percent(x: float) -> None:
    frac = convert_unit(x, "percent", "fraction")
    back = convert_unit(frac, "fraction", "percent")
    assert math.isclose(back, x, rel_tol=1e-12, abs_tol=1e-15)


@given(
    frac=st.floats(
        min_value=0.0001, max_value=1.0, allow_nan=False, allow_infinity=False
    ),
    pct=st.floats(
        min_value=1.0001, max_value=100.0, allow_nan=False, allow_infinity=False
    ),
)
def test_hypothesis_cross_scale_is_never_ambiguous(frac: float, pct: float) -> None:
    res_to_frac = normalise_to_reported_scale(measured=pct, reported=frac)
    assert not res_to_frac.ambiguous
    assert res_to_frac.scale_factor == pytest.approx(0.01)
    assert math.isclose(res_to_frac.value, pct / 100.0, rel_tol=1e-12, abs_tol=1e-15)

    res_to_pct = normalise_to_reported_scale(measured=frac, reported=pct)
    assert not res_to_pct.ambiguous
    assert res_to_pct.scale_factor == pytest.approx(100.0)
    assert math.isclose(res_to_pct.value, frac * 100.0, rel_tol=1e-12, abs_tol=1e-15)
