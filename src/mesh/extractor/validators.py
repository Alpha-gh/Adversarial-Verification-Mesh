"""Pure-code deterministic validators for Stage 1 claim proposals (zero LLM)."""

from __future__ import annotations

import logging
import posixpath
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any

from mesh.contracts.enums import OutputKind, ReasonCode
from mesh.contracts.models import Claim, NeedsSpec, OutputSpec, PaperRef
from mesh.ingest.models import ParsedTable, ReleaseAsset, TableCell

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
    is_percent = (
        cell.is_percent
        or "%" in col_label
        or "%" in cell.provenance.raw_text
    )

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
    unique_claims.sort(
        key=lambda c: (estimate_run_cost(c), -c.provenance.confidence, c.claim_id)
    )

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
