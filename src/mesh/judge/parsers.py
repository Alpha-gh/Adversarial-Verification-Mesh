# Stage 2 · Deterministic judge · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Pure-function metric extractors for logs, JSON payloads, and CSV text."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import subprocess
import sys
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

from jsonpath_ng.exceptions import JSONPathError
from jsonpath_ng.ext.parser import parse as parse_jsonpath

from mesh.contracts import OutputKind, OutputSpec

DEFAULT_MAX_INPUT_LENGTH = 1_048_576  # 1 MiB character cap
DEFAULT_MAX_PATTERN_LENGTH = 1_024
DEFAULT_REGEX_TIMEOUT_SECONDS = 2.0

ParseStatus = Literal["found", "not_found", "error"]
Occurrence = Literal["only", "first", "last"]
_VALID_OCCURRENCES = frozenset({"only", "first", "last"})


def _normalise_occurrence(occurrence: Any) -> str | None:
    """Validate and normalize occurrence values across str and StrEnum inputs."""
    raw = occurrence.value if hasattr(occurrence, "value") else occurrence
    if isinstance(raw, str) and raw in _VALID_OCCURRENCES:
        return raw
    return None


def _select_regex_match(
    compiled: re.Pattern[str], text: str, occ: str
) -> tuple[re.Match[str] | None, str | None]:
    """Select regex match under 'only', 'first', or 'last' occurrence semantics."""
    if occ == "first":
        return compiled.search(text), None
    if occ == "last":
        matches = deque(compiled.finditer(text), maxlen=1)
        return (matches[0] if matches else None), None
    it = compiled.finditer(text)
    first = next(it, None)
    if first is None:
        return None, None
    second = next(it, None)
    if second is not None:
        return None, "ambiguous match: multiple regex matches found for occurrence='only'"
    return first, None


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


def _check_pattern_length(pattern: str, max_pattern_length: int, kind: str) -> ParseResult | None:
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
    occ = _normalise_occurrence(occurrence)
    if occ is None:
        return ParseResult(status="error", reason=f"invalid occurrence mode: {occurrence!r}")
    if (err := _check_text_length(text, max_input_length)) is not None:
        return err
    if (err := _check_pattern_length(pattern, max_pattern_length, "regex pattern")) is not None:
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

    match, match_err = _select_regex_match(compiled, text, occ)
    if match_err is not None:
        return ParseResult(status="not_found", reason=match_err)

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
    occ = _normalise_occurrence(occurrence)
    if occ is None:
        return ParseResult(status="error", reason=f"invalid occurrence mode: {occurrence!r}")
    if (err := _check_pattern_length(path, max_pattern_length, "JSONPath expression")) is not None:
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
    if occ == "only" and len(matches) > 1:
        return ParseResult(
            status="not_found",
            reason=f"ambiguous match: {len(matches)} JSONPath values matched for occurrence='only'",
        )

    selected = matches[-1] if occ == "last" else matches[0]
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
        return ParseResult(status="error", reason="delimiter must be a single character")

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
            return ParseResult(status="not_found", reason=f"CSV column not found: {column!r}")
    else:
        col_idx = column

    if not data_rows:
        return ParseResult(status="not_found", reason="CSV has no data rows")

    try:
        target_row = data_rows[row]
    except IndexError:
        return ParseResult(status="not_found", reason=f"CSV row index out of range: {row}")

    if col_idx < 0 or col_idx >= len(target_row):
        return ParseResult(status="not_found", reason=f"CSV column index out of range: {col_idx}")

    cell = target_row[col_idx]
    num, raw_str, parse_err = _parse_finite_float(cell)
    if num is None:
        return ParseResult(status="error", raw=raw_str, reason=parse_err)
    return ParseResult(status="found", value=num, raw=raw_str)


_REGEX_WORKER_SCRIPT = """
import json, math, re, sys
from collections import deque

req = json.loads(sys.stdin.read())
text = req["text"]
pattern = req["pattern"]
flags = int(req["flags"])
occurrence = req["occurrence"]

compiled = re.compile(pattern, flags)
if occurrence == "first":
    match = compiled.search(text)
elif occurrence == "last":
    matches = deque(compiled.finditer(text), maxlen=1)
    match = matches[0] if matches else None
elif occurrence == "only":
    it = compiled.finditer(text)
    match = next(it, None)
    if match is not None and next(it, None) is not None:
        print(json.dumps({
            "status": "not_found",
            "reason": "ambiguous match: multiple regex matches found for occurrence='only'",
        }))
        raise SystemExit(0)
else:
    print(json.dumps({"status": "error", "reason": f"invalid occurrence mode: {occurrence!r}"}))
    raise SystemExit(0)

if match is None:
    print(json.dumps({"status": "not_found", "reason": "regex did not match"}))
    raise SystemExit(0)

captured = match.group(1)
if captured is None:
    print(json.dumps({
        "status": "not_found",
        "reason": "first capture group did not participate in match",
    }))
    raise SystemExit(0)

raw_str = captured.strip()
if not raw_str:
    print(json.dumps({
        "status": "error",
        "raw": captured,
        "reason": "extracted string is empty",
    }))
    raise SystemExit(0)

try:
    num = float(raw_str)
except ValueError:
    print(json.dumps({
        "status": "error",
        "raw": raw_str,
        "reason": f"non-numeric value: {raw_str!r}",
    }))
    raise SystemExit(0)

if not math.isfinite(num):
    print(json.dumps({
        "status": "error",
        "raw": raw_str,
        "reason": f"non-finite value: {raw_str!r}",
    }))
    raise SystemExit(0)

print(json.dumps({"status": "found", "value": num, "raw": raw_str}))
""".strip()


def extract_regex_with_timeout(
    text: str,
    pattern: str,
    *,
    timeout_seconds: float = DEFAULT_REGEX_TIMEOUT_SECONDS,
    flags: int = 0,
    occurrence: Occurrence = "first",
    max_input_length: int = DEFAULT_MAX_INPUT_LENGTH,
    max_pattern_length: int = DEFAULT_MAX_PATTERN_LENGTH,
) -> ParseResult:
    """Run regex extraction in an isolated child process with a hard wall-clock limit.

    A subprocess timeout is reported as ``status="not_found"`` so callers classify
    catastrophic backtracking as ``METRIC_NOT_FOUND`` rather than crashing.
    """
    if timeout_seconds <= 0:
        raise ValueError(f"timeout_seconds must be positive, got {timeout_seconds!r}")
    occ = _normalise_occurrence(occurrence)
    if occ is None:
        return ParseResult(status="error", reason=f"invalid occurrence mode: {occurrence!r}")
    if (err := _check_text_length(text, max_input_length)) is not None:
        return err
    if (err := _check_pattern_length(pattern, max_pattern_length, "regex pattern")) is not None:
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

    payload = json.dumps(
        {
            "text": text,
            "pattern": pattern,
            "flags": int(flags),
            "occurrence": occ,
        }
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _REGEX_WORKER_SCRIPT],
            input=payload,
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ParseResult(
            status="not_found",
            reason=f"regex parsing timed out after {timeout_seconds:.2f}s",
        )

    if proc.returncode != 0:
        detail = proc.stderr.strip() or f"regex worker exited with code {proc.returncode}"
        return ParseResult(status="error", reason=detail)

    try:
        result_obj = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return ParseResult(status="error", reason=f"invalid regex worker output: {exc}")

    status = result_obj.get("status")
    if status == "found":
        return ParseResult(
            status="found",
            value=float(result_obj["value"]),
            raw=result_obj.get("raw"),
        )
    if status == "not_found":
        return ParseResult(
            status="not_found",
            raw=result_obj.get("raw"),
            reason=result_obj.get("reason"),
        )
    return ParseResult(
        status="error",
        raw=result_obj.get("raw"),
        reason=result_obj.get("reason") or "regex extraction failed",
    )


def _parse_csv_pattern(pattern: str) -> tuple[int, int | str, str, bool]:
    """Parse an OutputSpec.pattern string for ``csv_cell`` extraction.

    Assumed ``csv_cell`` pattern formats (NOTE: Member A has not confirmed these
    formats yet; ``OutputSpec.pattern`` is a single string in contracts v0.1):
      1. JSON object string:
         ``{"row": 1, "column": "test_acc", "delimiter": ",", "has_header": true}``
         (all keys optional; ``row`` defaults to 0, ``column`` defaults to 0,
         ``delimiter`` defaults to ``","``, ``has_header`` defaults to ``True``).
      2. ``"<row>:<column>"`` where ``<row>`` is a signed integer (e.g. ``"-1:test_acc"``
         or ``"1:2"``) and ``<column>`` is parsed as an ``int`` if all digits (or ``-``+digits),
         otherwise treated as a header column name.
      3. Plain ``"<column>"`` (integer column index or header column name) with ``row=0``,
         ``delimiter=","``, ``has_header=True``.
    """
    stripped = pattern.strip()
    if stripped.startswith("{"):
        obj = json.loads(stripped)
        if not isinstance(obj, dict):
            raise ValueError("csv_cell JSON pattern must be an object")
        raw_row = obj.get("row", 0)
        if isinstance(raw_row, bool) or not isinstance(raw_row, int):
            raise ValueError("csv_cell JSON 'row' must be an integer")
        row = raw_row
        raw_col = obj.get("column", 0)
        if isinstance(raw_col, bool) or not isinstance(raw_col, (int, str)):
            raise ValueError("csv_cell JSON 'column' must be an int or string")
        column: int | str = raw_col
        raw_delim = obj.get("delimiter", ",")
        if not isinstance(raw_delim, str):
            raise ValueError("csv_cell JSON 'delimiter' must be a string")
        delimiter = raw_delim
        raw_header = obj.get("has_header", True)
        if not isinstance(raw_header, bool):
            raise ValueError("csv_cell JSON 'has_header' must be a boolean")
        has_header = raw_header
        return row, column, delimiter, has_header

    if ":" in stripped:
        row_part, col_part = stripped.split(":", 1)
        row = int(row_part.strip())
        col_str = col_part.strip()
        if col_str.lstrip("-").isdigit() and col_str not in {"", "-"}:
            return row, int(col_str), ",", True
        return row, col_str, ",", True

    if stripped.lstrip("-").isdigit() and stripped not in {"", "-"}:
        return 0, int(stripped), ",", True
    return 0, stripped, ",", True


def parse_output_spec(
    output_spec: OutputSpec,
    text: str,
    *,
    occurrence: Occurrence | None = None,
    regex_timeout_seconds: float = DEFAULT_REGEX_TIMEOUT_SECONDS,
) -> ParseResult:
    """Dispatch extraction according to ``OutputSpec.kind``.

    - ``OutputKind.REGEX``: executes via :func:`extract_regex_with_timeout`.
    - ``OutputKind.JSONPATH``: executes via :func:`extract_jsonpath`.
    - ``OutputKind.CSV_CELL``: parses ``output_spec.pattern`` using the assumed
      formats documented in :func:`_parse_csv_pattern` (unconfirmed by Member A)
      and executes via :func:`extract_csv_cell`.
    """
    raw_occ = occurrence if occurrence is not None else getattr(output_spec, "occurrence", None)
    resolved_occ_str = "only" if raw_occ is None else _normalise_occurrence(raw_occ)
    if resolved_occ_str is None:
        return ParseResult(status="error", reason=f"invalid occurrence mode: {raw_occ!r}")
    resolved_occ: Occurrence = resolved_occ_str  # type: ignore[assignment]

    if output_spec.kind == OutputKind.REGEX:
        return extract_regex_with_timeout(
            text,
            output_spec.pattern,
            timeout_seconds=regex_timeout_seconds,
            occurrence=resolved_occ,
        )
    if output_spec.kind == OutputKind.JSONPATH:
        return extract_jsonpath(text, output_spec.pattern, occurrence=resolved_occ)
    if output_spec.kind == OutputKind.CSV_CELL:
        try:
            row, column, delimiter, has_header = _parse_csv_pattern(output_spec.pattern)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            return ParseResult(status="error", reason=f"invalid csv_cell pattern: {exc}")
        return extract_csv_cell(
            text,
            row=row,
            column=column,
            delimiter=delimiter,
            has_header=has_header,
        )
    return ParseResult(status="error", reason=f"unsupported output kind: {output_spec.kind!r}")
