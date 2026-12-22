"""Narrow LLM proposal JSON schema and capped context prompt builder."""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from mesh.extractor.validators import (
    extract_readme_commands,
    extract_script_print_lines,
    validate_argv_allowlist,
)
from mesh.ingest.models import PaperMetadata, ParsedTable, RepoReconResult

LLM_PROPOSAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["proposals"],
    "properties": {
        "proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "table_id",
                    "row",
                    "column",
                    "dataset",
                    "metric",
                    "argv",
                    "cwd",
                    "output",
                    "timeout_s",
                ],
                "properties": {
                    "table_id": {"type": "string", "minLength": 1},
                    "row": {"type": "integer", "minimum": 0},
                    "column": {"type": "integer", "minimum": 0},
                    "dataset": {"type": "string", "minLength": 1},
                    "metric": {"type": "string", "minLength": 1},
                    "argv": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string", "minLength": 1},
                    },
                    "cwd": {"type": "string", "minLength": 1},
                    "output": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["kind", "pattern"],
                        "properties": {
                            "kind": {
                                "type": "string",
                                "enum": ["regex", "jsonpath", "csv_cell"],
                            },
                            "pattern": {"type": "string", "minLength": 1},
                        },
                    },
                    "seed": {"type": ["integer", "null"]},
                    "deterministic": {"type": "boolean"},
                    "timeout_s": {"type": "integer", "minimum": 1},
                },
            },
        }
    },
}

_RELEVANT_EXTS = frozenset({".py", ".sh", ".toml", ".txt", ".yml", ".yaml", ".cfg", ".json"})
_RELEVANT_NAMES = frozenset({"dockerfile", "makefile", "pipfile", "setup.py", "setup.cfg"})


@dataclass(frozen=True)
class ContextLimits:
    """Configurable caps keeping the Stage 1 prompt context compact."""

    max_tables: int = 8
    max_cells_per_table: int = 60
    max_readme_chars: int = 4000
    max_tree_paths: int = 120
    max_req_file_chars: int = 1500
    max_req_files: int = 5


def _table_has_numeric_cells(table: ParsedTable) -> bool:
    return any(cell.value is not None for row in table.rows for cell in row)


def _is_relevant_tree_path(path: str) -> bool:
    posix = PurePosixPath(path)
    name_lower = posix.name.lower()
    if name_lower in _RELEVANT_NAMES:
        return True
    if name_lower.startswith("requirements") and name_lower.endswith(".txt"):
        return True
    return posix.suffix.lower() in _RELEVANT_EXTS and not path.lower().startswith("docs/")


def _filter_relevant_tree(
    file_tree: Sequence[str],
    script_names: Sequence[str],
    req_paths: Sequence[str],
    limit: int,
) -> list[str]:
    prioritized: list[str] = []
    seen: set[str] = set()
    for path in (*script_names, *req_paths, *file_tree):
        if path in seen:
            continue
        if path in script_names or path in req_paths or _is_relevant_tree_path(path):
            prioritized.append(path)
            seen.add(path)
            if len(prioritized) >= limit:
                break
    return prioritized


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return f"{text[:max_chars]}\n... [truncated {len(text) - max_chars} chars]"


def build_claim_extraction_prompt(
    *,
    metadata: PaperMetadata,
    tables: Sequence[ParsedTable],
    recon: RepoReconResult,
    max_claims: int = 3,
    limits: ContextLimits | None = None,
) -> str:
    """Build compact untrusted user prompt text from parsed tables and repo recon.

    SECURITY: All output of this function must go ONLY into ``LLMRequest.user_prompt``,
    never into ``system_instruction``.
    """
    cfg = limits or ContextLimits()
    numeric_tables = [t for t in tables if _table_has_numeric_cells(t)][: cfg.max_tables]

    lines: list[str] = [
        f"Paper: {metadata.arxiv_id} — {metadata.title}",
        f"Goal: Propose up to {max_claims} reproducible claim candidates (more is fine; "
        "code validates and ranks).",
        "",
        "=== TABLES (UNTRUSTED DATA) ===",
    ]

    for table in numeric_tables:
        lines.append(
            f"Table id={table.table_id!r} label={table.label!r} source={table.source_kind} "
            f"caption={table.caption or ''!r}"
        )
        lines.append(f"Column headers: {table.column_headers}")
        lines.append(f"Row headers: {table.row_headers}")
        emitted = 0
        for row_idx, row in enumerate(table.rows):
            for col_idx, cell in enumerate(row):
                if cell.is_header or cell.value is None:
                    continue
                if emitted >= cfg.max_cells_per_table:
                    break
                row_label = row[0].text if row else ""
                col_label = (
                    table.column_headers[-1][col_idx]
                    if table.column_headers and col_idx < len(table.column_headers[-1])
                    else ""
                )
                lines.append(
                    f"  [r={row_idx}, c={col_idx}] row={row_label!r} col={col_label!r} "
                    f"raw={cell.provenance.raw_text!r} val={cell.value} "
                    f"pct={cell.is_percent} bold={cell.is_bold}"
                )
                emitted += 1
            if emitted >= cfg.max_cells_per_table:
                lines.append("  ... [additional numeric cells truncated]")
                break
        lines.append("")

    req_paths = [rf.path for rf in recon.requirement_files]
    relevant_tree = _filter_relevant_tree(
        recon.file_tree,
        recon.script_names,
        req_paths,
        cfg.max_tree_paths,
    )

    lines.extend(
        [
            "=== REPOSITORY METADATA (UNTRUSTED DATA) ===",
            f"Repo: {recon.repo.slug if recon.repo else 'NONE'} @ {recon.commit_sha or 'NONE'}",
            f"Scripts: {list(recon.script_names[:50])}",
            f"Relevant files ({len(relevant_tree)} shown): {relevant_tree}",
        ]
    )

    if recon.release_assets:
        asset_list = [f"{a.tag_name}/{a.name}" for a in recon.release_assets[:20]]
        lines.append(f"Release assets: {asset_list}")

    if recon.requirement_files:
        lines.append("")
        lines.append("=== REQUIREMENT FILES (UNTRUSTED DATA) ===")
        for rf in recon.requirement_files[: cfg.max_req_files]:
            if rf.content:
                lines.append(f"--- {rf.path} ---")
                lines.append(_truncate(rf.content, cfg.max_req_file_chars))
            else:
                lines.append(f"--- {rf.path} (content omitted) ---")

    if recon.script_contents:
        script_blocks: list[str] = []
        for sf in recon.script_contents[:5]:
            print_lines = extract_script_print_lines(sf.content, max_lines=30)
            if print_lines:
                script_blocks.append(f"--- {sf.path} ---")
                script_blocks.extend(print_lines)
        if script_blocks:
            lines.append("")
            lines.append("=== SCRIPT OUTPUT LINES (UNTRUSTED DATA) ===")
            lines.append(
                "Make output.pattern match the exact printed label for the claimed split "
                "and metric (avoid bare metric labels that also match validation output)."
            )
            lines.extend(script_blocks)

    if recon.readme:
        allowlisted_cmds = [
            shlex.join(cmd)
            for cmd in extract_readme_commands(recon.readme)
            if validate_argv_allowlist(cmd, ".", recon.file_tree).ok
        ][:30]
        if allowlisted_cmds:
            lines.append("")
            lines.append("=== README COMMANDS (UNTRUSTED DATA) ===")
            lines.append(
                "When proposing commands, copy all documented CLI flags verbatim "
                "for the matching dataset."
            )
            lines.extend(allowlisted_cmds)
        lines.append("")
        lines.append("=== README (UNTRUSTED DATA) ===")
        lines.append(_truncate(recon.readme, cfg.max_readme_chars))

    lines.append("")
    lines.append(
        "Return ONLY JSON matching the schema with proposals referencing exact "
        "(table_id, row, column) coordinates above."
    )
    return "\n".join(lines)
