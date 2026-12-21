"""Enumerations for frozen mesh contracts v0.1."""

from enum import StrEnum


class VerdictKind(StrEnum):
    """The four valid reproducibility verdicts."""

    MATCH_WITHIN_TOLERANCE = "MATCH_WITHIN_TOLERANCE"
    MISMATCH = "MISMATCH"
    BUILD_FAILED = "BUILD_FAILED"
    UNVERIFIABLE_NO_ARTIFACTS = "UNVERIFIABLE_NO_ARTIFACTS"


class ReasonCode(StrEnum):
    """Reason codes permitted within each verdict category."""

    # MATCH_WITHIN_TOLERANCE
    IN_BAND = "IN_BAND"
    EXACT = "EXACT"

    # MISMATCH
    OUTSIDE_BAND = "OUTSIDE_BAND"

    # BUILD_FAILED
    DEP_INSTALL_FAILED = "DEP_INSTALL_FAILED"
    IMPORT_ERROR = "IMPORT_ERROR"
    MISSING_FLAG = "MISSING_FLAG"
    ENTRYPOINT_NOT_FOUND = "ENTRYPOINT_NOT_FOUND"
    RUNTIME_ERROR = "RUNTIME_ERROR"

    # UNVERIFIABLE_NO_ARTIFACTS
    NO_REPO = "NO_REPO"
    PRIVATE_DATA = "PRIVATE_DATA"
    GPU_REQUIRED = "GPU_REQUIRED"
    TIMEOUT = "TIMEOUT"
    OOM = "OOM"
    METRIC_NOT_FOUND = "METRIC_NOT_FOUND"


VERDICT_REASON_CODES: dict[VerdictKind, frozenset[ReasonCode]] = {
    VerdictKind.MATCH_WITHIN_TOLERANCE: frozenset(
        {
            ReasonCode.IN_BAND,
            ReasonCode.EXACT,
        }
    ),
    VerdictKind.MISMATCH: frozenset(
        {
            ReasonCode.OUTSIDE_BAND,
        }
    ),
    VerdictKind.BUILD_FAILED: frozenset(
        {
            ReasonCode.DEP_INSTALL_FAILED,
            ReasonCode.IMPORT_ERROR,
            ReasonCode.MISSING_FLAG,
            ReasonCode.ENTRYPOINT_NOT_FOUND,
            ReasonCode.RUNTIME_ERROR,
        }
    ),
    VerdictKind.UNVERIFIABLE_NO_ARTIFACTS: frozenset(
        {
            ReasonCode.NO_REPO,
            ReasonCode.PRIVATE_DATA,
            ReasonCode.GPU_REQUIRED,
            ReasonCode.TIMEOUT,
            ReasonCode.OOM,
            ReasonCode.METRIC_NOT_FOUND,
        }
    ),
}


class ToleranceMode(StrEnum):
    """Supported tolerance comparison modes."""

    ABS = "abs"
    REL = "rel"


class OutputKind(StrEnum):
    """Supported parsers for extracting measured metric values."""

    REGEX = "regex"
    JSONPATH = "jsonpath"
    CSV_CELL = "csv_cell"


class OutputOccurrence(StrEnum):
    """Which match to select when a regex output pattern matches multiple times."""

    ONLY = "only"
    FIRST = "first"
    LAST = "last"


class BenchmarkCategory(StrEnum):
    """Category of a benchmark evaluation case."""

    SEEDED_ERROR = "seeded_error"
    VALID_CONTROL = "valid_control"


class PaperSourceKind(StrEnum):
    """Origin kind of a paper submitted to the mesh pipeline."""

    ARXIV = "arxiv"
    PDF_UPLOAD = "pdf_upload"
