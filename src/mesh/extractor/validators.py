"""Pure-code deterministic validators for Stage 1 claim proposals (zero LLM)."""

from __future__ import annotations

import ast
import logging
import posixpath
import re
import shlex
import sre_parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any

from mesh.contracts.enums import OutputKind, ReasonCode
from mesh.contracts.models import Claim, NeedsSpec, OutputSpec, PaperRef
from mesh.ingest.models import ParsedTable, ReleaseAsset, ScriptFile, TableCell

logger = logging.getLogger(__name__)

_SHELL_METACHAR_RE = re.compile(r"[;&|`><\n\r\x00]|\$\(")
_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")
_MODULE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_TABLE_NUM_RE = re.compile(r"table\s*(\d+)", re.IGNORECASE)
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_]+")
_RATIO_METRICS = frozenset(
    {"accuracy", "acc", "f1", "auc", "auroc", "precision", "recall", "iou", "map", "bleu", "rouge"}
)

_FORBIDDEN_EXECUTABLES = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "csh",
        "tcsh",
        "ksh",
        "fish",
        "cmd",
        "cmd.exe",
        "powershell",
        "pwsh",
        "env",
        "sudo",
        "eval",
        "exec",
        "curl",
        "wget",
        "rm",
        "chmod",
        "chown",
        "nc",
        "netcat",
        "socat",
        "git",
        "pip",
        "pip3",
    }
)
_FORBIDDEN_PYTHON_MODULES = frozenset(
    {
        "pip",
        "ensurepip",
        "venv",
        "code",
        "http.server",
    }
)
_PYTHON_BINARIES = frozenset({"python", "python3"})
_SEED_FLAGS = frozenset(
    {
        "--seed",
        "--random_seed",
        "--random-seed",
        "--manual_seed",
        "--manual-seed",
        "--torch_seed",
        "--np_seed",
    }
)
_README_SEED_PATTERNS = (
    re.compile(r"(?:torch\.manual_seed|random\.seed|np\.random\.seed)\s*\(\s*(\d+)\s*\)"),
    re.compile(r"--(?:random[_-])?seed[=\s]+(\d+)", re.IGNORECASE),
    re.compile(r"\bseed\s*[:=]\s*(\d+)\b", re.IGNORECASE),
)
_DETERMINISM_PATTERNS = (
    re.compile(r"use_deterministic_algorithms\s*\(\s*true\s*\)", re.IGNORECASE),
    re.compile(r"cudnn\.deterministic\s*=\s*true", re.IGNORECASE),
    re.compile(r"\bdeterministic\s*[:=]\s*true\b", re.IGNORECASE),
    re.compile(r"\bdeterministic\s+results\b", re.IGNORECASE),
    re.compile(r"\bfully\s+deterministic\b", re.IGNORECASE),
    re.compile(r"\breproducible\s+with\s+(?:--)?seed\b", re.IGNORECASE),
)
_GPU_NEGATION_RE = re.compile(
    r"\b(?:no\s+gpu|without\s+(?:a\s+)?gpu|gpu\s+not\s+required|cpu[\s\-]only)\b",
    re.IGNORECASE,
)
_GPU_POSITIVE_RE = re.compile(
    r"(?:--device[\s=]+cuda|--gpus?\b|torch\.cuda|\bnccl\b|\bmulti[\s\-]gpu\b|"
    r"\ba100\b|\bv100\b|\bh100\b|\brtx\s*\d|\bgpu\s+required\b|\brequires?\s+(?:a\s+)?gpu\b|"
    r"\bcuda\s*(?:>=|>|=|\d{2}))",
    re.IGNORECASE,
)
_ARTIFACT_URI_RE = re.compile(
    r"(?:hf://[^\s<>\"'()\[\]]+|https://huggingface\.co/[^\s<>\"'()\[\]]+)",
    re.IGNORECASE,
)
_PRIVATE_DATA_RE = re.compile(
    r"\b(?:private\s+dataset|request\s+access|restricted\s+access|gated\s+dataset|"
    r"cannot\s+be\s+redistributed|sign\s+(?:a\s+)?license\s+agreement)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationResult:
    """Result of a deterministic validator check."""

    ok: bool
    reason: str = ""
    reason_code: ReasonCode | None = None


@dataclass(frozen=True)
class GroundedCell:
    """Authoritative numeric grounding resolved strictly from parsed table data."""

    table: ParsedTable
    table_index: int
    row: int
    column: int
    cell: TableCell
    paper_ref: PaperRef
    reported: float
    reported_resolution: float


@dataclass(frozen=True)
class DroppedClaimRecord:
    """Diagnostic entry written to ``dropped.json`` (not part of ``ClaimsFile``)."""

    reason: str
    hint: str
    claim_id: str | None = None
    table_id: str | None = None
    row: int | None = None
    column: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "table_id": self.table_id,
            "row": self.row,
            "column": self.column,
            "reason": self.reason,
            "hint": self.hint,
        }


def _normalize_rel_path(cwd: str, target: str) -> str | None:
    if not target or "\\" in target or "\x00" in target:
        return None
    if target.startswith("/") or _DRIVE_LETTER_RE.match(target):
        return None
    base = cwd.strip() or "."
    if "\\" in base or base.startswith("/") or _DRIVE_LETTER_RE.match(base):
        return None
    joined = posixpath.normpath(posixpath.join(base, target))
    if joined == ".." or joined.startswith("../") or joined.startswith("/"):
        return None
    return joined


def _safe_cwd(cwd: str) -> str | None:
    cleaned = cwd.strip()
    if not cleaned:
        return None
    if "\\" in cleaned or "\x00" in cleaned or cleaned.startswith("/"):
        return None
    if _DRIVE_LETTER_RE.match(cleaned):
        return None
    norm = posixpath.normpath(cleaned)
    if norm == ".." or norm.startswith("../") or norm.startswith("/"):
        return None
    return norm


_HEADER_PERCENT_RE = re.compile(r"(?:%|\bpercent(?:age)?\b)", re.IGNORECASE)
_CAPTION_PERCENT_RE = re.compile(
    r"(?:\(\s*\\?%\s*\)|\bin\s+(?:%|percent(?:age)?)\b|"
    r"\b(?:accuracy|acc|error|err|f1|auroc|auc|precision|recall|score|rate|iou|map)\s*\(\s*\\?%\s*\))",
    re.IGNORECASE,
)
_NON_PERCENT_UNIT_RE = re.compile(
    r"(?:\(\s*(?:s|sec|ms|min|h|m|b|k|mb|gb|kb)\s*\)|"
    r"\b(?:time|latency|runtime|nodes?|edges?|params?|parameters?|memory|flops?|epochs?)\b)",
    re.IGNORECASE,
)
_SPLIT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("test", re.compile(r"\btest(?:ing)?\b", re.IGNORECASE)),
    ("val", re.compile(r"\bval(?:idation)?\b", re.IGNORECASE)),
    ("dev", re.compile(r"\bdev(?:elopment)?\b", re.IGNORECASE)),
    ("train", re.compile(r"\btrain(?:ing)?\b", re.IGNORECASE)),
)
_METRIC_SYNONYMS: tuple[tuple[str, ...], ...] = (
    ("accuracy", "acc"),
    ("f1", "f-1"),
    ("auroc", "auc"),
    ("precision", "prec"),
    ("recall",),
    ("loss",),
    ("error", "err"),
    ("iou", "miou"),
    ("map",),
)
_PRINT_LINE_RE = re.compile(r"\b(?:print|(?:logger|logging)\.(?:info|warning|debug|error))\s*\(")


def _is_implied_percent(
    cell: TableCell,
    col_label: str,
    matched_table: ParsedTable,
    col_idx: int,
) -> bool:
    if cell.is_percent or "%" in col_label or "%" in cell.provenance.raw_text:
        return True
    if _HEADER_PERCENT_RE.search(col_label):
        return True
    for header_row in matched_table.column_headers[:-1]:
        if col_idx < len(header_row) and _HEADER_PERCENT_RE.search(header_row[col_idx]):
            return True
    caption = matched_table.caption or ""
    return bool(
        caption
        and _CAPTION_PERCENT_RE.search(caption)
        and cell.value is not None
        and 0.0 <= abs(cell.value) <= 100.0
        and not _NON_PERCENT_UNIT_RE.search(col_label)
    )


def validate_grounding(
    proposal: Mapping[str, Any],
    tables: Sequence[ParsedTable],
    metric: str,
) -> tuple[GroundedCell | None, ValidationResult]:
    """Ground a proposal strictly against a numeric cell in the parsed tables."""
    table_id = str(proposal.get("table_id", "")).strip()
    row_idx = proposal.get("row")
    col_idx = proposal.get("column")

    if not isinstance(row_idx, int) or not isinstance(col_idx, int):
        return None, ValidationResult(
            False, "Proposal row and column must be integers.", ReasonCode.METRIC_NOT_FOUND
        )

    matched_table: ParsedTable | None = None
    matched_idx = -1
    for idx, tbl in enumerate(tables, start=1):
        if tbl.table_id == table_id or (tbl.label is not None and tbl.label == table_id):
            matched_table = tbl
            matched_idx = idx
            break

    if matched_table is None:
        return None, ValidationResult(
            False,
            f"Table {table_id!r} not found in parsed paper tables.",
            ReasonCode.METRIC_NOT_FOUND,
        )

    if row_idx < 0 or row_idx >= len(matched_table.rows):
        return None, ValidationResult(
            False,
            f"Row {row_idx} out of range for table {table_id!r}.",
            ReasonCode.METRIC_NOT_FOUND,
        )

    row_cells = matched_table.rows[row_idx]
    if col_idx < 0 or col_idx >= len(row_cells):
        return None, ValidationResult(
            False,
            f"Column {col_idx} out of range for table {table_id!r} row {row_idx}.",
            ReasonCode.METRIC_NOT_FOUND,
        )

    cell = row_cells[col_idx]
    if cell.is_header:
        return None, ValidationResult(
            False,
            f"Target cell ({table_id}, r={row_idx}, c={col_idx}) is a header cell.",
            ReasonCode.METRIC_NOT_FOUND,
        )

    if cell.value is None or cell.reported_resolution is None:
        return None, ValidationResult(
            False,
            f"Target cell ({table_id}, r={row_idx}, c={col_idx}) is not numeric: "
            f"{cell.provenance.raw_text!r}.",
            ReasonCode.METRIC_NOT_FOUND,
        )

    col_label = (
        matched_table.column_headers[-1][col_idx]
        if matched_table.column_headers and col_idx < len(matched_table.column_headers[-1])
        else ""
    )
    row_label = row_cells[0].text if row_cells else ""
    is_percent = _is_implied_percent(cell, col_label, matched_table, col_idx)

    if is_percent:
        cell_unit = "percent"
        reported = float(Decimal(str(cell.value)) / Decimal(100))
        reported_resolution = float(Decimal(str(cell.reported_resolution)) / Decimal(100))
    else:
        metric_lower = metric.strip().lower()
        is_ratio = 0.0 <= cell.value <= 1.0 and metric_lower in _RATIO_METRICS
        cell_unit = "ratio" if is_ratio else "unit"
        reported = float(cell.value)
        reported_resolution = float(cell.reported_resolution)

    table_display = matched_table.label or matched_table.table_id
    paper_ref = PaperRef(
        table=table_display,
        row_label=row_label,
        column_label=col_label,
        cell_text=cell.provenance.raw_text,
        cell_unit=cell_unit,
    )

    grounded = GroundedCell(
        table=matched_table,
        table_index=matched_idx,
        row=row_idx,
        column=col_idx,
        cell=cell,
        paper_ref=paper_ref,
        reported=reported,
        reported_resolution=reported_resolution,
    )
    return grounded, ValidationResult(True)


def _is_forbidden_module(module_name: str) -> bool:
    lower = module_name.lower()
    if lower in _FORBIDDEN_PYTHON_MODULES:
        return True
    return any(lower.startswith(f"{forbidden}.") for forbidden in _FORBIDDEN_PYTHON_MODULES)


def _module_exists_in_tree(module_name: str, file_set: frozenset[str]) -> bool:
    rel = module_name.replace(".", "/")
    candidates = (
        f"{rel}.py",
        f"{rel}/__init__.py",
        f"src/{rel}.py",
        f"src/{rel}/__init__.py",
    )
    return any(cand in file_set for cand in candidates)


def validate_argv_allowlist(
    argv: Sequence[str],
    cwd: str,
    file_tree: Sequence[str],
) -> ValidationResult:
    """Validate an argv command strictly against the allowlist and repo file tree."""
    if not argv:
        return ValidationResult(False, "argv must not be empty.", ReasonCode.METRIC_NOT_FOUND)

    norm_cwd = _safe_cwd(cwd)
    if norm_cwd is None:
        return ValidationResult(
            False, f"Invalid or escaping cwd: {cwd!r}.", ReasonCode.METRIC_NOT_FOUND
        )

    for token in argv:
        if not isinstance(token, str) or not token.strip():
            return ValidationResult(
                False, "argv tokens must be non-empty strings.", ReasonCode.METRIC_NOT_FOUND
            )
        if _SHELL_METACHAR_RE.search(token):
            return ValidationResult(
                False,
                f"Disallowed shell metacharacter in argv token: {token!r}.",
                ReasonCode.METRIC_NOT_FOUND,
            )

    file_set = frozenset(file_tree)
    exe = argv[0].strip()
    exe_base = PurePosixPath(exe).name.lower()

    if exe_base in _FORBIDDEN_EXECUTABLES:
        return ValidationResult(
            False,
            f"Disallowed executable in argv: {exe!r}.",
            ReasonCode.METRIC_NOT_FOUND,
        )

    if exe_base == "setup.py":
        return ValidationResult(
            False,
            "Executing setup.py is not allowed.",
            ReasonCode.METRIC_NOT_FOUND,
        )

    arg_start_idx = 1

    if exe_base in _PYTHON_BINARIES:
        if len(argv) < 2:
            return ValidationResult(
                False,
                "python invocation must specify a script path or -m <module>.",
                ReasonCode.METRIC_NOT_FOUND,
            )
        second = argv[1].strip()
        if second == "-c" or second.startswith("-c"):
            return ValidationResult(
                False,
                "Inline execution via 'python -c' is not allowed.",
                ReasonCode.METRIC_NOT_FOUND,
            )
        if second == "-m":
            if len(argv) < 3:
                return ValidationResult(
                    False,
                    "'python -m' requires a module name.",
                    ReasonCode.METRIC_NOT_FOUND,
                )
            mod_name = argv[2].strip()
            if not _MODULE_NAME_RE.match(mod_name):
                return ValidationResult(
                    False,
                    f"Invalid module name for 'python -m': {mod_name!r}.",
                    ReasonCode.METRIC_NOT_FOUND,
                )
            if _is_forbidden_module(mod_name):
                return ValidationResult(
                    False,
                    f"Disallowed module for 'python -m': {mod_name!r}.",
                    ReasonCode.METRIC_NOT_FOUND,
                )
            if not _module_exists_in_tree(mod_name, file_set):
                return ValidationResult(
                    False,
                    f"Module {mod_name!r} not found in repository file tree.",
                    ReasonCode.METRIC_NOT_FOUND,
                )
            arg_start_idx = 3
        else:
            if second.startswith("-"):
                return ValidationResult(
                    False,
                    f"Disallowed python interpreter flag before script: {second!r}.",
                    ReasonCode.METRIC_NOT_FOUND,
                )
            script_rel = _normalize_rel_path(norm_cwd, second)
            if script_rel is None:
                return ValidationResult(
                    False,
                    f"Script path escapes repository or is invalid: {second!r}.",
                    ReasonCode.METRIC_NOT_FOUND,
                )
            if PurePosixPath(script_rel).name.lower() == "setup.py":
                return ValidationResult(
                    False,
                    "Executing setup.py is not allowed.",
                    ReasonCode.METRIC_NOT_FOUND,
                )
            if script_rel not in file_set:
                return ValidationResult(
                    False,
                    f"Script {script_rel!r} not found in repository file tree.",
                    ReasonCode.METRIC_NOT_FOUND,
                )
            arg_start_idx = 2
    else:
        script_rel = _normalize_rel_path(norm_cwd, exe)
        if script_rel is None:
            return ValidationResult(
                False,
                f"Executable is not an allowed repo-local script: {exe!r}.",
                ReasonCode.METRIC_NOT_FOUND,
            )
        if PurePosixPath(script_rel).name.lower() == "setup.py":
            return ValidationResult(
                False,
                "Executing setup.py is not allowed.",
                ReasonCode.METRIC_NOT_FOUND,
            )
        if script_rel not in file_set:
            return ValidationResult(
                False,
                f"Repo-local script {script_rel!r} not found in repository file tree.",
                ReasonCode.METRIC_NOT_FOUND,
            )

    # Check remaining arguments for path escapes
    for token in argv[arg_start_idx:]:
        stripped = token.strip()
        if "://" in stripped:
            return ValidationResult(
                False,
                f"URL arguments are not allowed in argv: {stripped!r}.",
                ReasonCode.METRIC_NOT_FOUND,
            )
        candidate = (
            stripped.split("=", 1)[1] if "=" in stripped and stripped.startswith("-") else stripped
        )
        if candidate.startswith("/") or _DRIVE_LETTER_RE.match(candidate):
            return ValidationResult(
                False,
                f"Absolute path argument not allowed in argv: {token!r}.",
                ReasonCode.METRIC_NOT_FOUND,
            )
        if ".." in candidate.split("/") or ".." in candidate.split("\\"):
            return ValidationResult(
                False,
                f"Path traversal argument not allowed in argv: {token!r}.",
                ReasonCode.METRIC_NOT_FOUND,
            )

    return ValidationResult(True)


_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*([A-Za-z0-9_+\-]*)\s*$")
_SHELL_FENCE_LANGS = frozenset({"", "sh", "bash", "shell", "console", "zsh", "text", "plaintext"})
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _join_line_continuations(lines: Sequence[str]) -> list[str]:
    joined: list[str] = []
    buf = ""
    for raw in lines:
        stripped = raw.rstrip()
        if stripped.endswith("\\"):
            buf += stripped[:-1].rstrip() + " "
        else:
            joined.append(buf + stripped)
            buf = ""
    if buf.strip():
        joined.append(buf.strip())
    return joined


def _tokenize_command_line(line: str) -> list[str] | None:
    cleaned = line.strip()
    if not cleaned or cleaned.startswith("#"):
        return None
    if cleaned.startswith("$ ") or cleaned.startswith("> "):
        cleaned = cleaned[2:].strip()
    if not cleaned or cleaned.startswith("#"):
        return None
    try:
        tokens = shlex.split(cleaned, comments=True, posix=True)
    except ValueError:
        return None
    return tokens if tokens else None


def extract_readme_commands(readme: str) -> list[list[str]]:
    """Extract unique command-line argv lists from README code blocks and prompted lines."""
    if not readme:
        return []

    raw_cmd_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_eligible = False
    fence_buf: list[str] = []

    for line in readme.splitlines():
        match = _FENCE_RE.match(line)
        if match:
            marker, lang = match.group(1), match.group(2).lower()
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_eligible = lang in _SHELL_FENCE_LANGS
                fence_buf = []
            elif marker[0] == fence_char and len(marker) >= fence_len and not lang:
                if fence_eligible:
                    raw_cmd_lines.extend(_join_line_continuations(fence_buf))
                in_fence = False
                fence_buf = []
            continue

        if in_fence:
            if fence_eligible:
                fence_buf.append(line)
        elif line.lstrip().startswith("$ "):
            raw_cmd_lines.append(line.lstrip())

    if in_fence and fence_eligible and fence_buf:
        raw_cmd_lines.extend(_join_line_continuations(fence_buf))

    seen: set[tuple[str, ...]] = set()
    commands: list[list[str]] = []
    for raw_line in raw_cmd_lines:
        tokens = _tokenize_command_line(raw_line)
        if tokens is None:
            continue
        key = tuple(tokens)
        if key not in seen:
            seen.add(key)
            commands.append(tokens)
    return commands


def _command_target(argv: Sequence[str], cwd: str) -> tuple[str, str, int] | None:
    if not argv:
        return None
    norm_cwd = _safe_cwd(cwd) or "."
    exe_base = PurePosixPath(argv[0].strip()).name.lower()
    if exe_base in _PYTHON_BINARIES:
        if len(argv) >= 3 and argv[1].strip() == "-m":
            return ("module", argv[2].strip(), 3)
        if len(argv) >= 2 and not argv[1].strip().startswith("-"):
            rel = _normalize_rel_path(norm_cwd, argv[1].strip())
            if rel is None:
                return None
            return ("script", rel, 2)
        return None
    rel = _normalize_rel_path(norm_cwd, argv[0].strip())
    if rel is None:
        return None
    return ("script", rel, 1)


def _normalize_dataset_token(value: str) -> str:
    return _NON_ALNUM_RE.sub("", value.strip().lower())


def _extract_flags_and_positionals(
    args: Sequence[str],
) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    flags: dict[str, tuple[str, ...]] = {}
    positionals: list[str] = []
    idx = 0
    while idx < len(args):
        tok = args[idx].strip()
        if tok.startswith("-") and tok != "-":
            if "=" in tok:
                key, val = tok.split("=", 1)
                flags[key] = (val.strip(),)
                idx += 1
            elif idx + 1 < len(args) and not args[idx + 1].strip().startswith("-"):
                flags[tok] = (args[idx + 1].strip(),)
                idx += 2
            else:
                flags[tok] = ()
                idx += 1
        else:
            positionals.append(tok)
            idx += 1
    return flags, positionals


def _args_match_dataset(args: Sequence[str], dataset: str) -> bool:
    ds_norm = _normalize_dataset_token(dataset)
    if len(ds_norm) < 2:
        return False
    flags, positionals = _extract_flags_and_positionals(args)
    values = [*positionals]
    for fvals in flags.values():
        values.extend(fvals)
    return any(_normalize_dataset_token(v) == ds_norm for v in values)


def reconcile_argv_with_readme(
    argv: Sequence[str],
    *,
    dataset: str,
    readme: str,
    cwd: str,
    file_tree: Sequence[str],
) -> list[str]:
    """Preserve documented README CLI flags for the matching script and dataset.

    Only considers commands that pass ``validate_argv_allowlist`` and share the
    same script/module target and every non-conflicting flag already in ``argv``.
    Leaves ``argv`` unchanged if no unique superset match exists.
    """
    base_list = list(argv)
    if not readme or not dataset.strip():
        return base_list

    target = _command_target(base_list, cwd)
    if target is None:
        return base_list
    target_kind, target_name, base_arg_start = target
    base_flags, base_pos = _extract_flags_and_positionals(base_list[base_arg_start:])

    candidates: list[list[str]] = []
    for cmd in extract_readme_commands(readme):
        if not validate_argv_allowlist(cmd, cwd, file_tree).ok:
            continue
        cand_target = _command_target(cmd, cwd)
        if cand_target is None:
            continue
        c_kind, c_name, cand_arg_start = cand_target
        if (c_kind, c_name) != (target_kind, target_name):
            continue
        cand_args = cmd[cand_arg_start:]
        if not _args_match_dataset(cand_args, dataset):
            continue
        cand_flags, cand_pos = _extract_flags_and_positionals(cand_args)

        # Every flag already specified by the proposal must agree in value.
        if any(
            k not in cand_flags
            or tuple(_normalize_dataset_token(v) for v in v_tuple)
            != tuple(_normalize_dataset_token(v) for v in cand_flags[k])
            for k, v_tuple in base_flags.items()
        ):
            continue
        base_pos_norm = {_normalize_dataset_token(p) for p in base_pos}
        cand_pos_norm = {_normalize_dataset_token(p) for p in cand_pos}
        if not base_pos_norm <= cand_pos_norm:
            continue

        # Only consider candidates that actually add documented flags/arguments.
        if len(cand_flags) > len(base_flags) or len(cand_pos) > len(base_pos):
            candidates.append(cmd)

    if len(candidates) == 1:
        chosen = candidates[0]
        if validate_argv_allowlist(chosen, cwd, file_tree).ok:
            return chosen
    elif len(candidates) > 1:
        logger.info(
            "Multiple compatible README commands found for %s (%s); keeping proposed argv.",
            target_name,
            dataset,
        )
    return base_list


def extract_script_print_lines(content: str, *, max_lines: int = 30) -> list[str]:
    """Extract concise print/logger call lines from untrusted Python script text."""
    if not content or max_lines <= 0:
        return []
    lines = content.splitlines()
    found: list[str] = []
    seen: set[str] = set()
    idx = 0
    while idx < len(lines) and len(found) < max_lines:
        raw = lines[idx]
        if _PRINT_LINE_RE.search(raw):
            snippet = raw.strip()
            depth = snippet.count("(") - snippet.count(")")
            look = idx + 1
            while depth > 0 and look < len(lines) and look - idx < 4:
                nxt = lines[look].strip()
                snippet = f"{snippet} {nxt}"
                depth += nxt.count("(") - nxt.count(")")
                look += 1
            if len(snippet) > 200:
                snippet = snippet[:197] + "..."
            if snippet not in seen:
                seen.add(snippet)
                found.append(snippet)
            idx = look
            continue
        idx += 1
    return found


_FORMAT_PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")
_PERCENT_PLACEHOLDER_RE = re.compile(
    r"(?<!%)%(?:\([^)]+\))?[#0\- +]?(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrs]"
)
_LEADING_SEP_RE = re.compile(r"^[\s|,;:/\-]+")


@dataclass(frozen=True)
class _PrintTemplate:
    rendered_line: str
    pairs: tuple[tuple[str, str], ...]


def _clean_segment_label(raw: str) -> str:
    return _LEADING_SEP_RE.sub("", raw).strip()


def _template_from_split_parts(parts: Sequence[str], *, start_counter: int) -> _PrintTemplate:
    rendered_chunks: list[str] = []
    pairs: list[tuple[str, str]] = []
    counter = start_counter
    for idx, literal in enumerate(parts):
        rendered_chunks.append(literal)
        if idx + 1 < len(parts):
            placeholder_val = f"0.{5001 + counter}"
            counter += 1
            rendered_chunks.append(placeholder_val)
            label = _clean_segment_label(literal)
            if label and re.search(r"[A-Za-z]", label):
                pairs.append((label, placeholder_val))
    return _PrintTemplate(rendered_line="".join(rendered_chunks), pairs=tuple(pairs))


def _extract_print_templates(content: str) -> list[_PrintTemplate]:
    """Parse print/logger calls via AST (never executes code) into rendered synthetic lines."""
    if not content:
        return []
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return []

    templates: list[_PrintTemplate] = []
    seen_lines: set[str] = set()
    counter = 0

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        is_print = isinstance(node.func, ast.Name) and node.func.id == "print"
        is_log = (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in {"info", "warning", "debug", "error"}
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in {"logger", "logging"}
        )
        if not (is_print or is_log):
            continue

        tpl: _PrintTemplate | None = None
        first = node.args[0]

        if (
            isinstance(first, ast.Call)
            and isinstance(first.func, ast.Attribute)
            and first.func.attr == "format"
            and isinstance(first.func.value, ast.Constant)
            and isinstance(first.func.value.value, str)
        ):
            parts = _FORMAT_PLACEHOLDER_RE.split(first.func.value.value)
            if len(parts) > 1:
                tpl = _template_from_split_parts(parts, start_counter=counter)
                counter += len(parts) - 1
        elif isinstance(first, ast.JoinedStr):
            rendered_chunks: list[str] = []
            pairs: list[tuple[str, str]] = []
            last_literal = ""
            for elem in first.values:
                if isinstance(elem, ast.Constant) and isinstance(elem.value, str):
                    rendered_chunks.append(elem.value)
                    last_literal += elem.value
                elif isinstance(elem, ast.FormattedValue):
                    placeholder_val = f"0.{5001 + counter}"
                    counter += 1
                    rendered_chunks.append(placeholder_val)
                    label = _clean_segment_label(last_literal)
                    if label and re.search(r"[A-Za-z]", label):
                        pairs.append((label, placeholder_val))
                    last_literal = ""
            if pairs:
                tpl = _PrintTemplate(rendered_line="".join(rendered_chunks), pairs=tuple(pairs))
        elif (
            isinstance(first, ast.BinOp)
            and isinstance(first.op, ast.Mod)
            and isinstance(first.left, ast.Constant)
            and isinstance(first.left.value, str)
        ):
            parts = _PERCENT_PLACEHOLDER_RE.split(first.left.value)
            if len(parts) > 1:
                tpl = _template_from_split_parts(parts, start_counter=counter)
                counter += len(parts) - 1
        elif len(node.args) > 1:
            rendered_chunks = []
            pairs = []
            pending_label = ""
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    rendered_chunks.append(arg.value)
                    pending_label = f"{pending_label} {arg.value}".strip()
                else:
                    placeholder_val = f"0.{5001 + counter}"
                    counter += 1
                    if rendered_chunks:
                        rendered_chunks.append(" ")
                    rendered_chunks.append(placeholder_val)
                    label = _clean_segment_label(pending_label)
                    if label and re.search(r"[A-Za-z]", label):
                        pairs.append((label, placeholder_val))
                    pending_label = ""
            if pairs:
                tpl = _PrintTemplate(rendered_line="".join(rendered_chunks), pairs=tuple(pairs))

        if tpl is not None and tpl.pairs and tpl.rendered_line not in seen_lines:
            seen_lines.add(tpl.rendered_line)
            templates.append(tpl)

    return templates


def _extract_label_prefixes_from_script(content: str) -> list[str]:
    labels: list[str] = []
    seen: set[str] = set()
    for tpl in _extract_print_templates(content):
        for label, _ in tpl.pairs:
            if label not in seen:
                seen.add(label)
                labels.append(label)
    return labels


def _infer_split_keyword(*texts: str) -> str | None:
    combined = " ".join(texts)
    matched = [name for name, pat in _SPLIT_PATTERNS if pat.search(combined)]
    return matched[0] if len(matched) == 1 else None


def _metric_terms(metric: str) -> tuple[str, ...]:
    lowered = metric.lower()
    terms: list[str] = []
    for group in _METRIC_SYNONYMS:
        if any(re.search(rf"\b{re.escape(tok)}\b", lowered) for tok in group):
            terms.extend(group)
    if not terms:
        terms.extend(tok for tok in re.findall(r"[a-z0-9]+", lowered) if len(tok) >= 3)
    return tuple(dict.fromkeys(terms))


def _build_regex_for_label(label: str) -> str:
    parts = label.strip().split()
    escaped = r"\s+".join(re.escape(part) for part in parts)
    return rf"{escaped}\s*([0-9.]+)"


def _select_target_scripts(
    script_contents: Sequence[ScriptFile],
    argv: Sequence[str],
    cwd: str,
) -> tuple[list[ScriptFile], str]:
    target = _command_target(argv, cwd)
    target_name = target[1] if target is not None else "unknown"
    selected: list[ScriptFile] = []
    if target is not None and target[0] == "script":
        selected = [s for s in script_contents if s.path == target[1]]
    if not selected:
        selected = list(script_contents)
    return selected, target_name


def _collect_matches_across_templates(
    pattern: re.Pattern[str],
    templates: Sequence[_PrintTemplate],
) -> list[tuple[str, str]]:
    """Return all (rendered_line, matched_value) hits across templates."""
    hits: list[tuple[str, str]] = []
    for tpl in templates:
        for found in pattern.findall(tpl.rendered_line):
            value = found if isinstance(found, str) else str(found[0])
            hits.append((tpl.rendered_line, value))
    return hits


_NON_CAPTURING_GROUP_RE = re.compile(r"\(\?:((?:[^()\\]|\\.)+)\)")
_PLAIN_LABEL_ALT_RE = re.compile(r"^(?:[A-Za-z0-9_:\-.,/ ]|\\s[+*]?|\\[.: \-])+$")


def _split_unescaped_pipes(group_body: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    idx = 0
    length = len(group_body)
    while idx < length:
        ch = group_body[idx]
        if ch == "\\" and idx + 1 < length:
            buf.append(ch)
            buf.append(group_body[idx + 1])
            idx += 2
            continue
        if ch == "|":
            parts.append("".join(buf))
            buf = []
            idx += 1
            continue
        buf.append(ch)
        idx += 1
    parts.append("".join(buf))
    return parts


def _normalize_label_alt(alt: str) -> str:
    cleaned = re.sub(r"\\s[+*]?", " ", alt)
    cleaned = re.sub(r"\\([.: \-])", r"\1", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def _tighten_label_group(match: re.Match[str]) -> str:
    body = match.group(1)
    alts = _split_unescaped_pipes(body)
    if len(alts) < 2:
        return match.group(0)
    if not all(
        alt and _PLAIN_LABEL_ALT_RE.match(alt) and re.search(r"[A-Za-z]", alt) for alt in alts
    ):
        return match.group(0)

    normalized = [_normalize_label_alt(alt) for alt in alts]
    kept: list[str] = []
    for idx, (raw_alt, norm_alt) in enumerate(zip(alts, normalized, strict=True)):
        if not norm_alt:
            kept.append(raw_alt)
            continue
        is_subsumed = False
        subsumed_re = re.compile(rf"(?:^|\b){re.escape(norm_alt)}(?:\b|$)")
        for other_idx, other_norm in enumerate(normalized):
            if other_idx == idx or len(other_norm) <= len(norm_alt):
                continue
            if subsumed_re.search(other_norm):
                is_subsumed = True
                break
        if not is_subsumed:
            kept.append(raw_alt)

    if len(kept) == len(alts) or not kept:
        return match.group(0)
    if len(kept) == 1:
        return kept[0]
    return f"(?:{'|'.join(kept)})"


def tighten_redundant_label_alternations(out_spec: OutputSpec) -> OutputSpec:
    """Drop shorter label alternatives subsumed by a longer alternative in the same group.

    Source-independent: e.g. ``(?:Test Accuracy|Accuracy):?\\s*([0-9.]+)`` becomes
    ``Test Accuracy:?\\s*([0-9.]+)`` so it cannot also match ``Validation Accuracy:``.
    """
    if out_spec.kind != OutputKind.REGEX:
        return out_spec

    rewritten = _NON_CAPTURING_GROUP_RE.sub(_tighten_label_group, out_spec.pattern)
    if rewritten == out_spec.pattern:
        return out_spec
    try:
        return OutputSpec(
            kind=OutputKind.REGEX,
            pattern=rewritten,
            occurrence=out_spec.occurrence,
        )
    except ValueError:
        return out_spec


def _ast_has_required_alpha_label(parsed: Any) -> bool:
    """Return True if the regex AST requires an alphabetic literal outside capture groups."""
    for opcode, av in parsed:
        if opcode == sre_parse.LITERAL and chr(int(av)).isalpha():
            return True
        if opcode == sre_parse.SUBPATTERN:
            group_id, _add_flags, _del_flags, subpattern = av
            # Skip capturing groups (they match the metric number, not a label).
            if group_id is None and _ast_has_required_alpha_label(subpattern):
                return True
        elif opcode in {
            sre_parse.MAX_REPEAT,
            sre_parse.MIN_REPEAT,
            sre_parse.POSSESSIVE_REPEAT,
        }:
            min_count, _max_count, subpattern = av
            if min_count > 0 and _ast_has_required_alpha_label(subpattern):
                return True
        elif opcode == sre_parse.BRANCH:
            _none, branches = av
            if branches and all(_ast_has_required_alpha_label(b) for b in branches):
                return True
    return False


def pattern_has_text_label(pattern: str) -> bool:
    """Return True if a regex pattern requires an alphabetic text label outside its capture."""
    try:
        parsed = sre_parse.parse(pattern)
    except re.error:
        return False
    return _ast_has_required_alpha_label(parsed)


def _reject_if_unlabeled(out_spec: OutputSpec) -> ValidationResult | None:
    if pattern_has_text_label(out_spec.pattern):
        return None
    return ValidationResult(
        False,
        f"Output pattern {out_spec.pattern!r} has no required text label identifying the metric.",
        ReasonCode.METRIC_NOT_FOUND,
    )


def validate_and_refine_output_pattern(
    out_spec: OutputSpec,
    *,
    metric: str,
    col_label: str,
    table_caption: str | None,
    script_contents: Sequence[ScriptFile],
    argv: Sequence[str],
    cwd: str,
) -> tuple[OutputSpec | None, ValidationResult]:
    """Tighten or reject a regex output pattern that can match multiple script values.

    Applies source-independent alternation tightening unconditionally first. When
    script source is available, attempts to tighten ambiguous/unlabeled patterns from
    parsed print statements. A regex pattern with no required text label is never
    accepted.
    """
    if out_spec.kind != OutputKind.REGEX:
        return out_spec, ValidationResult(True)

    out_spec = tighten_redundant_label_alternations(out_spec)

    if not script_contents:
        target = _command_target(argv, cwd)
        target_name = target[1] if target is not None else "unknown"
        logger.info(
            "Script source unavailable for %s; cannot verify output pattern uniqueness.",
            target_name,
        )
        unlabeled = _reject_if_unlabeled(out_spec)
        if unlabeled is not None:
            return None, unlabeled
        return out_spec, ValidationResult(True)

    selected_scripts, target_name = _select_target_scripts(script_contents, argv, cwd)
    templates: list[_PrintTemplate] = []
    seen_rendered: set[str] = set()
    for script in selected_scripts:
        for tpl in _extract_print_templates(script.content):
            if tpl.rendered_line not in seen_rendered:
                seen_rendered.add(tpl.rendered_line)
                templates.append(tpl)

    if not templates:
        unlabeled = _reject_if_unlabeled(out_spec)
        if unlabeled is not None:
            return None, unlabeled
        return out_spec, ValidationResult(True)

    try:
        current_re = re.compile(out_spec.pattern)
    except re.error as exc:
        return None, ValidationResult(
            False, f"Invalid regex in output spec: {exc}", ReasonCode.METRIC_NOT_FOUND
        )

    hits = _collect_matches_across_templates(current_re, templates)
    all_pairs = [pair for tpl in templates for pair in tpl.pairs]
    matched_values = {val for _, val in hits}
    matched_labels = [lbl for lbl, val in all_pairs if val in matched_values]

    implied_split = _infer_split_keyword(metric, col_label, table_caption or "")
    split_pat = next((pat for name, pat in _SPLIT_PATTERNS if name == implied_split), None)

    is_ambiguous = len(hits) > 1
    wrong_split = (
        split_pat is not None
        and len(matched_labels) == 1
        and not split_pat.search(matched_labels[0])
    )
    is_unlabeled = not pattern_has_text_label(out_spec.pattern)
    if not (is_ambiguous or wrong_split or is_unlabeled):
        return out_spec, ValidationResult(True)

    terms = _metric_terms(metric)
    candidates: list[tuple[str, str]] = []
    seen_cand_labels: set[str] = set()
    for lbl, val in all_pairs:
        if split_pat is not None and not split_pat.search(lbl):
            continue
        if terms and not any(
            re.search(rf"\b{re.escape(term)}\b", lbl, re.IGNORECASE) for term in terms
        ):
            continue
        if lbl not in seen_cand_labels:
            seen_cand_labels.add(lbl)
            candidates.append((lbl, val))

    if len(candidates) == 1:
        chosen_label, chosen_val = candidates[0]
        refined_pattern = _build_regex_for_label(chosen_label)
        try:
            refined_re = re.compile(refined_pattern)
        except re.error:
            refined_re = None
        if refined_re is not None:
            refined_hits = _collect_matches_across_templates(refined_re, templates)
            if len(refined_hits) == 1 and refined_hits[0][1] == chosen_val:
                return (
                    OutputSpec(
                        kind=OutputKind.REGEX,
                        pattern=refined_pattern,
                        occurrence=out_spec.occurrence,
                    ),
                    ValidationResult(True),
                )

    if is_ambiguous:
        return None, ValidationResult(
            False,
            f"Output pattern {out_spec.pattern!r} is ambiguous against script {target_name!r} "
            f"print statements (matched {len(hits)} values) and could not be uniquely tightened.",
            ReasonCode.METRIC_NOT_FOUND,
        )
    unlabeled = _reject_if_unlabeled(out_spec)
    if unlabeled is not None:
        return None, unlabeled
    return out_spec, ValidationResult(True)


def refine_output_pattern_from_scripts(
    out_spec: OutputSpec,
    *,
    metric: str,
    col_label: str,
    table_caption: str | None,
    script_contents: Sequence[ScriptFile],
    argv: Sequence[str],
    cwd: str,
) -> OutputSpec:
    """Backward-compatible wrapper returning a tightened OutputSpec or the original."""
    refined, res = validate_and_refine_output_pattern(
        out_spec,
        metric=metric,
        col_label=col_label,
        table_caption=table_caption,
        script_contents=script_contents,
        argv=argv,
        cwd=cwd,
    )
    if res.ok and refined is not None:
        return refined
    return out_spec


def validate_output_spec(
    raw_output: Mapping[str, Any],
) -> tuple[OutputSpec | None, ValidationResult]:
    """Validate and construct a contract ``OutputSpec``."""
    kind_raw = raw_output.get("kind")
    pattern = raw_output.get("pattern")
    if not isinstance(kind_raw, str) or not isinstance(pattern, str) or not pattern.strip():
        return None, ValidationResult(
            False,
            "Output spec requires string kind and non-empty pattern.",
            ReasonCode.METRIC_NOT_FOUND,
        )
    try:
        kind = OutputKind(kind_raw)
    except ValueError:
        return None, ValidationResult(
            False, f"Unsupported output kind: {kind_raw!r}.", ReasonCode.METRIC_NOT_FOUND
        )
    if kind == OutputKind.REGEX:
        try:
            re.compile(pattern)
        except re.error as exc:
            return None, ValidationResult(
                False, f"Invalid regex in output spec: {exc}", ReasonCode.METRIC_NOT_FOUND
            )
    return OutputSpec(kind=kind, pattern=pattern), ValidationResult(True)


def clamp_timeout(
    timeout_s: int,
    *,
    min_timeout_s: int = 30,
    max_timeout_s: int = 600,
) -> int:
    """Clamp proposed timeout to ``[min_timeout_s, max_timeout_s]`` (max 600s default)."""
    return max(min_timeout_s, min(max_timeout_s, int(timeout_s)))


def resolve_seed_and_determinism(
    argv: Sequence[str],
    readme: str,
) -> tuple[int | None, bool]:
    """Infer seed and deterministic flag strictly from argv or README evidence.

    Never trusts LLM-proposed ``seed`` or ``deterministic`` values.
    """
    argv_seed: int | None = None
    idx = 0
    while idx < len(argv):
        token = argv[idx].strip()
        if token in _SEED_FLAGS and idx + 1 < len(argv):
            val = argv[idx + 1].strip()
            if val.isdigit():
                argv_seed = int(val)
                break
        if "=" in token:
            flag, val = token.split("=", 1)
            if flag.strip() in _SEED_FLAGS and val.strip().isdigit():
                argv_seed = int(val.strip())
                break
        idx += 1

    if argv_seed is not None:
        return argv_seed, True

    readme_seed: int | None = None
    for pat in _README_SEED_PATTERNS:
        match = pat.search(readme)
        if match is not None:
            readme_seed = int(match.group(1))
            break

    readme_det = any(pat.search(readme) for pat in _DETERMINISM_PATTERNS)
    if readme_seed is not None and readme_det:
        return readme_seed, True

    return None, False


def detect_needs(
    *,
    readme: str,
    argv: Sequence[str],
    release_assets: Sequence[ReleaseAsset],
) -> NeedsSpec:
    """Detect hardware and external artifact requirements strictly from evidence."""
    argv_text = " ".join(argv)
    combined = f"{argv_text}\n{readme}"

    has_positive_gpu = _GPU_POSITIVE_RE.search(argv_text) is not None or (
        _GPU_POSITIVE_RE.search(readme) is not None and _GPU_NEGATION_RE.search(readme) is None
    )

    artifacts: set[str] = set()
    for asset in release_assets:
        if asset.name and (asset.name in argv_text or asset.name in readme):
            artifacts.add(asset.download_url)
    for match in _ARTIFACT_URI_RE.finditer(combined):
        artifacts.add(match.group(0).rstrip(".,;:)]}>'\""))

    return NeedsSpec(gpu=has_positive_gpu, artifacts=sorted(artifacts))


def detect_private_data_hint(readme: str, argv: Sequence[str]) -> bool:
    """Return True if README or argv strongly indicates private/restricted dataset access."""
    combined = f"{' '.join(argv)}\n{readme}"
    return _PRIVATE_DATA_RE.search(combined) is not None


def adjust_confidence_for_mentions(
    base_confidence: float,
    *,
    dataset: str,
    metric: str,
    table: ParsedTable,
    readme: str,
) -> float:
    """Lower confidence when proposed dataset or metric is absent from table/README."""
    corpus_parts: list[str] = [table.caption or "", readme]
    for h_row in table.column_headers:
        corpus_parts.extend(h_row)
    corpus_parts.extend(table.row_headers)
    corpus = " ".join(corpus_parts).lower()

    confidence = base_confidence
    ds_norm = dataset.strip().lower()
    if ds_norm and ds_norm not in corpus:
        confidence -= 0.15

    metric_norm = metric.strip().lower()
    metric_tokens = [tok for tok in re.split(r"[\s_\-]+", metric_norm) if len(tok) >= 2]
    metric_found = metric_norm in corpus or (
        bool(metric_tokens) and all(tok in corpus for tok in metric_tokens)
    )
    if metric_norm and not metric_found:
        confidence -= 0.15

    return round(max(0.1, min(1.0, confidence)), 4)


def _table_slug(table: ParsedTable, table_index: int) -> str:
    raw_label = table.label or table.table_id
    num_match = _TABLE_NUM_RE.search(table.caption or "")
    if raw_label and raw_label != f"table_{table_index}":
        return _SAFE_SLUG_RE.sub("_", raw_label.replace(":", "_")).strip("_").lower()
    if num_match is not None:
        return f"tab{num_match.group(1)}"
    return f"tab{table_index}"


def build_claim_id(
    arxiv_id: str,
    table: ParsedTable,
    table_index: int,
    row: int,
    column: int,
) -> str:
    """Build a stable deterministic claim ID such as ``arxiv:2401.01234v2#tab2.r3.c2``."""
    slug = _table_slug(table, table_index)
    return f"arxiv:{arxiv_id}#{slug}.r{row}.c{column}"


def build_pdf_claim_id(
    source_sha256: str,
    table: ParsedTable,
    table_index: int,
    row: int,
    column: int,
) -> str:
    """Build a stable deterministic PDF claim ID: ``pdf:<sha256[:12]>#<table>.r<row>.c<col>``."""
    prefix = source_sha256.strip().lower()[:12]
    slug = _table_slug(table, table_index)
    return f"pdf:{prefix}#{slug}.r{row}.c{column}"


def estimate_run_cost(claim: Claim) -> float:
    """Deterministic run-cost heuristic (lower score = cheaper / preferred)."""
    cost = claim.entry.timeout_s / 600.0
    if claim.needs.gpu:
        cost += 10.0
    cost += 2.0 * len(claim.needs.artifacts)
    if claim.entry.deterministic:
        cost -= 1.0
    if claim.entry.seed is not None:
        cost -= 0.5
    return cost


def dedupe_and_select_top(
    claims: Sequence[Claim],
    *,
    max_claims: int = 3,
) -> tuple[list[Claim], list[DroppedClaimRecord]]:
    """Deduplicate claims, rank by estimated run cost, and keep the top ``max_claims``."""
    dropped: list[DroppedClaimRecord] = []
    by_cell_key: dict[tuple[str, str, str], Claim] = {}
    by_id: dict[str, Claim] = {}

    for claim in claims:
        cell_key = (
            claim.paper_ref.table,
            claim.paper_ref.row_label,
            claim.paper_ref.column_label,
        )
        existing = by_cell_key.get(cell_key) or by_id.get(claim.claim_id)
        if existing is None:
            by_cell_key[cell_key] = claim
            by_id[claim.claim_id] = claim
            continue

        # Keep cheaper, then higher-confidence claim.
        new_rank = (estimate_run_cost(claim), -claim.provenance.confidence)
        old_rank = (estimate_run_cost(existing), -existing.provenance.confidence)
        if new_rank < old_rank:
            by_id.pop(existing.claim_id, None)
            dropped.append(
                DroppedClaimRecord(
                    claim_id=existing.claim_id,
                    reason="duplicate claim cell (lower rank)",
                    hint=f"{existing.paper_ref.table} {existing.paper_ref.row_label}",
                )
            )
            by_cell_key[cell_key] = claim
            by_id[claim.claim_id] = claim
        else:
            dropped.append(
                DroppedClaimRecord(
                    claim_id=claim.claim_id,
                    reason="duplicate claim cell",
                    hint=f"{claim.paper_ref.table} {claim.paper_ref.row_label}",
                )
            )

    unique_claims = list(by_id.values())
    unique_claims.sort(key=lambda c: (estimate_run_cost(c), -c.provenance.confidence, c.claim_id))

    kept = unique_claims[: max(0, max_claims)]
    overflow = unique_claims[max(0, max_claims) :]
    for claim in overflow:
        reason = f"exceeded max_claims limit ({max_claims})"
        logger.info("Dropping claim %s: %s", claim.claim_id, reason)
        dropped.append(
            DroppedClaimRecord(
                claim_id=claim.claim_id,
                reason=reason,
                hint=f"{claim.paper_ref.table} {claim.paper_ref.row_label}",
            )
        )

    return kept, dropped
