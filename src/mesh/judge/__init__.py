# Stage 2 · Deterministic judge · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Stage 2 pure-function judge core: parsers, unit normaliser, tolerance engine, classifier."""

from .classifier import (
    JUDGE_VERSION,
    ClassificationResult,
    classify_failure,
    extract_traceback,
)
from .parsers import (
    DEFAULT_MAX_INPUT_LENGTH,
    DEFAULT_MAX_PATTERN_LENGTH,
    DEFAULT_REGEX_TIMEOUT_SECONDS,
    Occurrence,
    ParseResult,
    ParseStatus,
    extract_csv_cell,
    extract_jsonpath,
    extract_regex,
    extract_regex_with_timeout,
    parse_output_spec,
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
    "DEFAULT_REGEX_TIMEOUT_SECONDS",
    "JUDGE_VERSION",
    "ClassificationResult",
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
    "classify_failure",
    "convert_unit",
    "evaluate_tolerance",
    "extract_csv_cell",
    "extract_jsonpath",
    "extract_regex",
    "extract_regex_with_timeout",
    "extract_traceback",
    "infer_resolution",
    "infer_scale",
    "normalise_to_reported_scale",
    "parse_output_spec",
    "round_to_resolution",
]
