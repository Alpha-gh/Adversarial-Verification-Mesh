# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Unit and Hypothesis property tests for the Stage 2 tolerance engine."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mesh.judge.tolerance import (
    ToleranceConfig,
    evaluate_tolerance,
    infer_resolution,
    round_to_resolution,
)


def test_acceptance_outside_band_mismatch() -> None:
    res = evaluate_tolerance(
        reported=0.912,
        runs=[0.864, 0.865, 0.863],
        reported_resolution=0.001,
        tolerance=ToleranceConfig(mode="abs", value=0.005),
    )
    assert res.verdict == "MISMATCH"
    assert res.reason == "OUTSIDE_BAND"
    assert res.effective_band == 0.005
    assert res.measured_agg == 0.864
    assert res.measured_min == 0.863
    assert res.measured_max == 0.865
    assert res.delta == -0.048
    assert res.in_band_runs == (False, False, False)


def test_acceptance_one_run_in_band_match() -> None:
    res = evaluate_tolerance(
        reported=0.912,
        runs=[0.910, 0.870, 0.860],
        reported_resolution=0.001,
        tolerance=ToleranceConfig(mode="abs", value=0.005),
    )
    assert res.verdict == "MATCH_WITHIN_TOLERANCE"
    assert res.reason == "IN_BAND"
    assert res.in_band_runs == (True, False, False)


def test_effective_band_uses_half_reported_resolution_when_larger() -> None:
    assert infer_resolution("91.2") == 0.1
    assert infer_resolution("0.910") == 0.001
    assert infer_resolution("91") == 1.0

    res = evaluate_tolerance(
        reported=0.9,
        runs=[0.95],
        reported_resolution=0.1,
        tolerance=ToleranceConfig(mode="abs", value=0.005),
    )
    assert res.effective_band == 0.05
    assert res.verdict == "MATCH_WITHIN_TOLERANCE"
    assert res.reason == "IN_BAND"


def test_relative_tolerance_mode() -> None:
    res = evaluate_tolerance(
        reported=0.8,
        runs=[0.84],
        reported_resolution=0.001,
        tolerance=ToleranceConfig(mode="rel", value=0.05),
    )
    assert res.effective_band == 0.04
    assert res.verdict == "MATCH_WITHIN_TOLERANCE"
    assert res.reason == "IN_BAND"


def test_exact_mode_round_half_up_and_effective_band_info() -> None:
    cfg = ToleranceConfig(exact=True)
    match_res = evaluate_tolerance(
        reported=0.912,
        runs=[0.860, 0.9124],
        reported_resolution=0.001,
        tolerance=cfg,
    )
    assert match_res.verdict == "MATCH_WITHIN_TOLERANCE"
    assert match_res.reason == "EXACT"
    assert match_res.effective_band == 0.0005
    assert match_res.in_band_runs == (False, True)

    half_up_away = evaluate_tolerance(
        reported=0.912,
        runs=[0.9125],
        reported_resolution=0.001,
        tolerance=cfg,
    )
    assert half_up_away.verdict == "MISMATCH"
    assert half_up_away.reason == "OUTSIDE_BAND"

    half_up_towards = evaluate_tolerance(
        reported=0.912,
        runs=[0.9115],
        reported_resolution=0.001,
        tolerance=cfg,
    )
    assert half_up_towards.verdict == "MATCH_WITHIN_TOLERANCE"
    assert half_up_towards.reason == "EXACT"


def test_invalid_inputs_raise_value_error() -> None:
    with pytest.raises(ValueError):
        evaluate_tolerance(0.9, [], reported_resolution=0.001)
    with pytest.raises(ValueError):
        evaluate_tolerance(0.9, [0.9], reported_resolution=0.0)
    with pytest.raises(ValueError):
        evaluate_tolerance(
            0.9,
            [0.9],
            reported_resolution=0.001,
            tolerance=ToleranceConfig(value=-0.01),
        )
    with pytest.raises(ValueError):
        evaluate_tolerance(float("nan"), [0.9], reported_resolution=0.001)
    with pytest.raises(ValueError):
        infer_resolution("")


@given(
    rep_int=st.integers(min_value=0, max_value=1000),
    tol_int=st.integers(min_value=0, max_value=100),
    res_exp=st.sampled_from([-4, -3, -2, -1]),
    mode=st.sampled_from(["abs", "rel"]),
)
def test_hypothesis_exact_band_edge_boundaries(
    rep_int: int,
    tol_int: int,
    res_exp: int,
    mode: str,
) -> None:
    res_dec = Decimal(1).scaleb(res_exp)
    rep_dec = Decimal(rep_int) * Decimal("0.001")
    tol_dec = Decimal(tol_int) * Decimal("0.001")
    configured = tol_dec if mode == "abs" else abs(rep_dec) * tol_dec
    band_dec = max(configured, Decimal("0.5") * res_dec)

    cfg = ToleranceConfig(mode=mode, value=float(tol_dec))  # type: ignore[arg-type]
    rep = float(rep_dec)
    res = float(res_dec)

    at_upper = evaluate_tolerance(
        rep, [float(rep_dec + band_dec)], reported_resolution=res, tolerance=cfg
    )
    at_lower = evaluate_tolerance(
        rep, [float(rep_dec - band_dec)], reported_resolution=res, tolerance=cfg
    )
    assert at_upper.verdict == "MATCH_WITHIN_TOLERANCE"
    assert at_lower.verdict == "MATCH_WITHIN_TOLERANCE"

    eps = Decimal("0.000001")
    outside_upper = evaluate_tolerance(
        rep,
        [float(rep_dec + band_dec + eps)],
        reported_resolution=res,
        tolerance=cfg,
    )
    outside_lower = evaluate_tolerance(
        rep,
        [float(rep_dec - band_dec - eps)],
        reported_resolution=res,
        tolerance=cfg,
    )
    assert outside_upper.verdict == "MISMATCH"
    assert outside_lower.verdict == "MISMATCH"


@given(
    rep_int=st.integers(min_value=0, max_value=1000),
    res_exp=st.sampled_from([-3, -2, -1]),
    offset_steps=st.integers(min_value=-499, max_value=499),
)
def test_hypothesis_rounding_idempotence_and_exact_mode(
    rep_int: int,
    res_exp: int,
    offset_steps: int,
) -> None:
    res_dec = Decimal(1).scaleb(res_exp)
    rep_dec = Decimal(rep_int) * res_dec
    # Strictly within (-0.5 * res, +0.5 * res) so ROUND_HALF_UP always maps to rep_dec.
    meas_dec = rep_dec + (Decimal(offset_steps) / Decimal(1000)) * res_dec

    res = float(res_dec)
    rep = float(rep_dec)
    meas = float(meas_dec)

    rounded_once = round_to_resolution(meas, res)
    rounded_twice = round_to_resolution(rounded_once, res)
    assert rounded_once == rounded_twice == rep

    exact_res = evaluate_tolerance(
        rep,
        [meas],
        reported_resolution=res,
        tolerance=ToleranceConfig(exact=True),
    )
    assert exact_res.verdict == "MATCH_WITHIN_TOLERANCE"
    assert exact_res.reason == "EXACT"


@given(
    rep=st.decimals(min_value="0", max_value="1", places=3),
    d1=st.decimals(min_value="0", max_value="0.5", places=4),
    d2=st.decimals(min_value="0", max_value="0.5", places=4),
    tol=st.decimals(min_value="0", max_value="0.2", places=4),
)
def test_hypothesis_monotonic_verdicts_when_shifting_measurement(
    rep: Decimal,
    d1: Decimal,
    d2: Decimal,
    tol: Decimal,
) -> None:
    small_d, large_d = (d1, d2) if d1 <= d2 else (d2, d1)
    cfg = ToleranceConfig(mode="abs", value=float(tol))

    res_near = evaluate_tolerance(
        float(rep),
        [float(rep + small_d)],
        reported_resolution=0.001,
        tolerance=cfg,
    )
    res_far = evaluate_tolerance(
        float(rep),
        [float(rep + large_d)],
        reported_resolution=0.001,
        tolerance=cfg,
    )
    if res_far.verdict == "MATCH_WITHIN_TOLERANCE":
        assert res_near.verdict == "MATCH_WITHIN_TOLERANCE"

    wider_cfg = ToleranceConfig(mode="abs", value=float(tol + Decimal("0.01")))
    res_wider = evaluate_tolerance(
        float(rep),
        [float(rep + large_d)],
        reported_resolution=0.001,
        tolerance=wider_cfg,
    )
    if res_far.verdict == "MATCH_WITHIN_TOLERANCE":
        assert res_wider.verdict == "MATCH_WITHIN_TOLERANCE"
