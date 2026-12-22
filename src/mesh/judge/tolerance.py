# Stage 2 · Deterministic judge · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Pure-function tolerance engine on the normalised 0-1 scale."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

ToleranceMode = Literal["abs", "rel"]
Verdict = Literal["MATCH_WITHIN_TOLERANCE", "MISMATCH"]
VerdictReason = Literal["IN_BAND", "EXACT", "OUTSIDE_BAND"]

_HALF = Decimal("0.5")
_ONE = Decimal(1)


@dataclass(frozen=True)
class ToleranceConfig:
    """Tolerance specification; defaults to abs 0.005 on a 0-1 scale."""

    mode: ToleranceMode = "abs"
    value: float = 0.005
    exact: bool = False


@dataclass(frozen=True)
class ToleranceResult:
    """Outcome of comparing one or more normalised runs against a reported metric."""

    verdict: Verdict
    reason: VerdictReason
    reported: float
    reported_resolution: float
    effective_band: float
    measured_agg: float
    measured_min: float
    measured_max: float
    delta: float
    in_band_runs: tuple[bool, ...]
    exact: bool


def infer_resolution(reported_text: str) -> float:
    """Infer decimal resolution from a reported number string (e.g. '91.2' -> 0.1)."""
    cleaned = reported_text.strip()
    if not cleaned:
        raise ValueError("reported_text must not be empty")
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"invalid numeric string: {reported_text!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"reported_text must be finite, got {reported_text!r}")

    exponent = dec.as_tuple().exponent
    if not isinstance(exponent, int):
        raise TypeError(f"unexpected non-integer exponent for {reported_text!r}")
    return float(_ONE.scaleb(exponent))


def _to_decimal(value: float, name: str) -> Decimal:
    """Validate finiteness and convert float to exact base-10 Decimal via str()."""
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return Decimal(str(value))


def _round_decimal_to_resolution(value: Decimal, resolution: Decimal) -> Decimal:
    """Round a Decimal to the nearest multiple of resolution using ROUND_HALF_UP."""
    return (value / resolution).quantize(_ONE, rounding=ROUND_HALF_UP) * resolution


def round_to_resolution(value: float, reported_resolution: float) -> float:
    """Round value to reported_resolution using ROUND_HALF_UP."""
    val_dec = _to_decimal(value, "value")
    res_dec = _to_decimal(reported_resolution, "reported_resolution")
    if res_dec <= 0:
        raise ValueError(
            f"reported_resolution must be positive, got {reported_resolution!r}"
        )
    return float(_round_decimal_to_resolution(val_dec, res_dec))


def evaluate_tolerance(
    reported: float,
    runs: Sequence[float],
    *,
    reported_resolution: float,
    tolerance: ToleranceConfig | None = None,
) -> ToleranceResult:
    """Evaluate normalised 0-1 runs against reported with exact Decimal arithmetic."""
    if not runs:
        raise ValueError("runs must contain at least one measurement")

    cfg = tolerance if tolerance is not None else ToleranceConfig()
    rep_dec = _to_decimal(reported, "reported")
    res_dec = _to_decimal(reported_resolution, "reported_resolution")
    if res_dec <= 0:
        raise ValueError(
            f"reported_resolution must be positive, got {reported_resolution!r}"
        )

    tol_dec = _to_decimal(cfg.value, "tolerance.value")
    if tol_dec < 0:
        raise ValueError(f"tolerance.value must be non-negative, got {cfg.value!r}")

    run_decs = [_to_decimal(run, f"runs[{idx}]") for idx, run in enumerate(runs)]

    half_res_dec = _HALF * res_dec
    if cfg.exact:
        effective_band_dec = half_res_dec
        in_band = tuple(
            _round_decimal_to_resolution(run_dec, res_dec) == rep_dec
            for run_dec in run_decs
        )
        matched = any(in_band)
        verdict: Verdict = "MATCH_WITHIN_TOLERANCE" if matched else "MISMATCH"
        reason: VerdictReason = "EXACT" if matched else "OUTSIDE_BAND"
    else:
        configured_dec = tol_dec if cfg.mode == "abs" else abs(rep_dec) * tol_dec
        effective_band_dec = max(configured_dec, half_res_dec)
        in_band = tuple(
            abs(run_dec - rep_dec) <= effective_band_dec for run_dec in run_decs
        )
        matched = any(in_band)
        verdict = "MATCH_WITHIN_TOLERANCE" if matched else "MISMATCH"
        reason = "IN_BAND" if matched else "OUTSIDE_BAND"

    agg_dec = sum(run_decs, Decimal(0)) / Decimal(len(run_decs))
    min_dec = min(run_decs)
    max_dec = max(run_decs)
    delta_dec = agg_dec - rep_dec

    return ToleranceResult(
        verdict=verdict,
        reason=reason,
        reported=float(rep_dec),
        reported_resolution=float(res_dec),
        effective_band=float(effective_band_dec),
        measured_agg=float(agg_dec),
        measured_min=float(min_dec),
        measured_max=float(max_dec),
        delta=float(delta_dec),
        in_band_runs=in_band,
        exact=cfg.exact,
    )
