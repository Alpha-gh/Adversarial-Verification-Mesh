# Stage 2 · Deterministic judge · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Pure-function percent vs. fraction unit normaliser."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

KnownUnitScale = Literal["fraction", "percent"]
UnitScale = Literal["fraction", "percent", "unknown"]

_HUNDRED = Decimal(100)
_AMBIGUOUS_RATIO_LOW = 80.0
_AMBIGUOUS_RATIO_HIGH = 125.0


@dataclass(frozen=True)
class NormalisedUnitResult:
    """Outcome of normalising a measured value onto the reported value's scale."""

    value: float
    reported_scale: UnitScale
    measured_scale: UnitScale
    scale_factor: float
    ambiguous: bool
    reason: str | None = None


def convert_unit(
    value: float,
    from_scale: KnownUnitScale,
    to_scale: KnownUnitScale,
) -> float:
    """Convert a finite value between fraction (0-1) and percent (0-100)."""
    if not math.isfinite(value):
        raise ValueError(f"value must be finite, got {value!r}")
    if from_scale == to_scale:
        return float(value)
    dec = Decimal(str(value))
    if from_scale == "fraction" and to_scale == "percent":
        return float(dec * _HUNDRED)
    return float(dec / _HUNDRED)


def infer_scale(value: float) -> UnitScale:
    """Infer whether a numeric value sits on the fraction [0, 1] or percent (1, 100] scale."""
    if not math.isfinite(value) or value < 0.0 or value > 100.0:
        return "unknown"
    if value > 1.0:
        return "percent"
    return "fraction"


def normalise_to_reported_scale(
    measured: float,
    reported: float,
    *,
    reported_unit: KnownUnitScale | None = None,
    measured_unit: KnownUnitScale | None = None,
) -> NormalisedUnitResult:
    """Normalise measured onto reported's scale, flagging ambiguous cases without converting."""
    if not math.isfinite(measured) or not math.isfinite(reported):
        return NormalisedUnitResult(
            value=measured,
            reported_scale="unknown",
            measured_scale="unknown",
            scale_factor=1.0,
            ambiguous=True,
            reason="non-finite reported or measured value",
        )

    if reported_unit is not None and measured_unit is not None:
        converted = convert_unit(measured, measured_unit, reported_unit)
        factor = (
            1.0
            if reported_unit == measured_unit
            else (100.0 if reported_unit == "percent" else 0.01)
        )
        return NormalisedUnitResult(
            value=converted,
            reported_scale=reported_unit,
            measured_scale=measured_unit,
            scale_factor=factor,
            ambiguous=False,
        )

    if reported == 0.0:
        return NormalisedUnitResult(
            value=measured,
            reported_scale="unknown",
            measured_scale=infer_scale(measured),
            scale_factor=1.0,
            ambiguous=True,
            reason="reported value is zero; scale is indeterminate",
        )

    if reported < 0.0 or reported > 100.0 or measured < 0.0 or measured > 100.0:
        return NormalisedUnitResult(
            value=measured,
            reported_scale=infer_scale(reported),
            measured_scale=infer_scale(measured),
            scale_factor=1.0,
            ambiguous=True,
            reason="value outside [0, 100]; percent vs. fraction scale does not apply",
        )

    rep_scale = infer_scale(reported)
    meas_scale = infer_scale(measured)

    if rep_scale == "fraction" and meas_scale == "fraction":
        if measured > 0.0:
            ratio = max(reported, measured) / min(reported, measured)
            if _AMBIGUOUS_RATIO_LOW <= ratio <= _AMBIGUOUS_RATIO_HIGH:
                return NormalisedUnitResult(
                    value=measured,
                    reported_scale="fraction",
                    measured_scale="fraction",
                    scale_factor=1.0,
                    ambiguous=True,
                    reason="both values in (0, 1] differ by ~100x; unit scale is ambiguous",
                )
        return NormalisedUnitResult(
            value=measured,
            reported_scale="fraction",
            measured_scale="fraction",
            scale_factor=1.0,
            ambiguous=False,
        )

    if rep_scale == "percent" and meas_scale == "percent":
        return NormalisedUnitResult(
            value=measured,
            reported_scale="percent",
            measured_scale="percent",
            scale_factor=1.0,
            ambiguous=False,
        )

    # Exactly one value is in (1, 100] and the other is in [0, 1] (with reported > 0).
    if rep_scale == "fraction" and meas_scale == "percent":
        return NormalisedUnitResult(
            value=convert_unit(measured, "percent", "fraction"),
            reported_scale="fraction",
            measured_scale="percent",
            scale_factor=0.01,
            ambiguous=False,
        )

    return NormalisedUnitResult(
        value=convert_unit(measured, "fraction", "percent"),
        reported_scale="percent",
        measured_scale="fraction",
        scale_factor=100.0,
        ambiguous=False,
    )
