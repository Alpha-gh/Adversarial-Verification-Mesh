"""Stage 2 pure-function judge core: parsers, unit normaliser, tolerance engine."""

from .parsers import (
    DEFAULT_MAX_INPUT_LENGTH,
    DEFAULT_MAX_PATTERN_LENGTH,
    Occurrence,
    ParseResult,
    ParseStatus,
    extract_csv_cell,
    extract_jsonpath,
    extract_regex,
)
from .tolerance import (
    ToleranceConfig,
    ToleranceMode,
    ToleranceResult,
    Verdict,
    VerdictReason,
    evaluate_tolerance,
    infer_resolution,
    round_to_resolution,
)
from .units import (
    KnownUnitScale,
    NormalisedUnitResult,
    UnitScale,
    convert_unit,
    infer_scale,
    normalise_to_reported_scale,
)

__all__ = [
    "DEFAULT_MAX_INPUT_LENGTH",
    "DEFAULT_MAX_PATTERN_LENGTH",
    "KnownUnitScale",
    "NormalisedUnitResult",
    "Occurrence",
    "ParseResult",
    "ParseStatus",
    "ToleranceConfig",
    "ToleranceMode",
    "ToleranceResult",
    "UnitScale",
    "Verdict",
    "VerdictReason",
    "convert_unit",
    "evaluate_tolerance",
    "extract_csv_cell",
    "extract_jsonpath",
    "extract_regex",
    "infer_resolution",
    "infer_scale",
    "normalise_to_reported_scale",
    "round_to_resolution",
]
