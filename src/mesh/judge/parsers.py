"""Pure-function metric extractors for logs, JSON payloads, and CSV text."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

from jsonpath_ng.exceptions import JSONPathError
from jsonpath_ng.ext.parser import parse as parse_jsonpath

DEFAULT_MAX_INPUT_LENGTH = 1_048_576  # 1 MiB character cap
DEFAULT_MAX_PATTERN_LENGTH = 1_024

ParseStatus = Literal["found", "not_found", "error"]
Occurrence = Literal["first", "last"]


@dataclass(frozen=True)
class ParseResult:
    """Typed extraction outcome; missing matches never raise exceptions."""

    status: ParseStatus
    value: float | None = None
    raw: str | None = None
    reason: str | None = None

    @property
    def is_found(self) -> bool:
        """Return True when a finite numeric value was extracted."""
        return self.status == "found" and self.value is not None


def _parse_finite_float(raw_value: Any) -> tuple[float | None, str, str | None]:
    """Convert an extracted scalar into a finite float without raising."""
    if isinstance(raw_value, bool):
        return None, str(raw_value), "extracted value is a boolean, not a number"
    if isinstance(raw_value, (int, float)):
        num = float(raw_value)
        raw_str = str(raw_value)
    elif isinstance(raw_value, str):
        raw_str = raw_value.strip()
        if not raw_str:
            return None, raw_value, "extracted string is empty"
        try:
            num = float(raw_str)
        except ValueError:
            return None, raw_str, f"non-numeric value: {raw_str!r}"
    else:
        return (
            None,
            repr(raw_value),
            f"unsupported value type: {type(raw_value).__name__}",
        )

    if not math.isfinite(num):
        return None, raw_str, f"non-finite value: {raw_str!r}"
    return num, raw_str, None


def _check_text_length(text: str, max_input_length: int) -> ParseResult | None:
    """Return a typed error result if input text exceeds the length cap."""
    if len(text) > max_input_length:
        return ParseResult(
            status="error",
            reason=f"input length {len(text)} exceeds limit {max_input_length}",
        )
    return None


def _check_pattern_length(
    pattern: str, max_pattern_length: int, kind: str
) -> ParseResult | None:
    """Return a typed error result if a pattern/path exceeds the length cap."""
    if not pattern:
        return ParseResult(status="error", reason=f"{kind} must not be empty")
    if len(pattern) > max_pattern_length:
        return ParseResult(
            status="error",
            reason=f"{kind} length {len(pattern)} exceeds limit {max_pattern_length}",
        )
    return None


def extract_regex(
    text: str,
    pattern: str,
    *,
    flags: int = 0,
    occurrence: Occurrence = "first",
    max_input_length: int = DEFAULT_MAX_INPUT_LENGTH,
    max_pattern_length: int = DEFAULT_MAX_PATTERN_LENGTH,
) -> ParseResult:
    """Extract a finite float from the first capture group of a regex match."""
    if (err := _check_text_length(text, max_input_length)) is not None:
        return err
    if (
        err := _check_pattern_length(pattern, max_pattern_length, "regex pattern")
    ) is not None:
        return err

    try:
        compiled = re.compile(pattern, flags)
    except re.error as exc:
        return ParseResult(status="error", reason=f"invalid regex pattern: {exc}")

    if compiled.groups < 1:
        return ParseResult(
            status="error",
            reason="regex pattern must contain at least one capture group",
        )

    match: re.Match[str] | None = None
    if occurrence == "first":
        match = compiled.search(text)
    else:
        matches = deque(compiled.finditer(text), maxlen=1)
        match = matches[0] if matches else None

    if match is None:
        return ParseResult(status="not_found", reason="regex did not match")

    captured = match.group(1)
    if captured is None:
        return ParseResult(
            status="not_found",
            reason="first capture group did not participate in match",
        )

    num, raw_str, parse_err = _parse_finite_float(captured)
    if num is None:
        return ParseResult(status="error", raw=raw_str, reason=parse_err)
    return ParseResult(status="found", value=num, raw=raw_str)


def extract_jsonpath(
    payload: str | Any,
    path: str,
    *,
    occurrence: Occurrence = "first",
    max_input_length: int = DEFAULT_MAX_INPUT_LENGTH,
    max_pattern_length: int = DEFAULT_MAX_PATTERN_LENGTH,
) -> ParseResult:
    """Extract a finite float using a JSONPath expression from a JSON string or object."""
    if (
        err := _check_pattern_length(path, max_pattern_length, "JSONPath expression")
    ) is not None:
        return err

    data: Any
    if isinstance(payload, str):
        if (err := _check_text_length(payload, max_input_length)) is not None:
            return err
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            return ParseResult(status="error", reason=f"invalid JSON payload: {exc}")
    else:
        data = payload

    try:
        expr = parse_jsonpath(path)
    except (
        JSONPathError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
    ) as exc:
        return ParseResult(status="error", reason=f"invalid JSONPath expression: {exc}")

    try:
        matches = expr.find(data)
    except (
        JSONPathError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
    ) as exc:
        return ParseResult(status="error", reason=f"JSONPath evaluation failed: {exc}")

    if not matches:
        return ParseResult(status="not_found", reason="JSONPath matched no values")

    selected = matches[0] if occurrence == "first" else matches[-1]
    num, raw_str, parse_err = _parse_finite_float(selected.value)
    if num is None:
        return ParseResult(status="error", raw=raw_str, reason=parse_err)
    return ParseResult(status="found", value=num, raw=raw_str)


def extract_csv_cell(
    csv_text: str,
    *,
    row: int = 0,
    column: int | str = 0,
    delimiter: str = ",",
    has_header: bool = True,
    max_input_length: int = DEFAULT_MAX_INPUT_LENGTH,
) -> ParseResult:
    """Extract a finite float from a specific CSV row and column (by header or index)."""
    if (err := _check_text_length(csv_text, max_input_length)) is not None:
        return err
    if len(delimiter) != 1:
        return ParseResult(
            status="error", reason="delimiter must be a single character"
        )

    try:
        rows = list(csv.reader(io.StringIO(csv_text), delimiter=delimiter))
    except csv.Error as exc:
        return ParseResult(status="error", reason=f"invalid CSV input: {exc}")

    if not rows:
        return ParseResult(status="not_found", reason="CSV input is empty")

    if has_header:
        header = rows[0]
        data_rows = rows[1:]
    else:
        header = []
        data_rows = rows

    if isinstance(column, str):
        if not has_header:
            return ParseResult(
                status="error",
                reason="column name lookup requires has_header=True",
            )
        try:
            col_idx = header.index(column)
        except ValueError:
            return ParseResult(
                status="not_found", reason=f"CSV column not found: {column!r}"
            )
    else:
        col_idx = column

    if not data_rows:
        return ParseResult(status="not_found", reason="CSV has no data rows")

    try:
        target_row = data_rows[row]
    except IndexError:
        return ParseResult(
            status="not_found", reason=f"CSV row index out of range: {row}"
        )

    if col_idx < 0 or col_idx >= len(target_row):
        return ParseResult(
            status="not_found", reason=f"CSV column index out of range: {col_idx}"
        )

    cell = target_row[col_idx]
    num, raw_str, parse_err = _parse_finite_float(cell)
    if num is None:
        return ParseResult(status="error", raw=raw_str, reason=parse_err)
    return ParseResult(status="found", value=num, raw=raw_str)
