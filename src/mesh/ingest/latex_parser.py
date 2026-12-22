"""Pure-Python LaTeX table parser turning tabular environments into cell grids."""

from __future__ import annotations

import re
from dataclasses import dataclass

from mesh.ingest.cells import (
    _read_braced_group,
    _skip_optional_bracket,
    clean_cell_text,
    parse_cell_value,
)
from mesh.ingest.models import (
    LATEX_DEFAULT_CONFIDENCE,
    CellProvenance,
    ParsedTable,
    TableCell,
)

_TABULAR_ENVS = ("tabular*", "tabularx", "tabulary", "tabular")
_TABULAR_ENV_PATTERN = "|".join(re.escape(name) for name in _TABULAR_ENVS)
_BEGIN_TABLE_RE = re.compile(r"\\begin\{(table\*?)\}")
_END_TABLE_TEMPLATE = r"\\end\{{{env}\}}"
_BEGIN_TABULAR_RE = re.compile(rf"\\begin\{{({_TABULAR_ENV_PATTERN})\}}")
_COMMENT_ENV_RE = re.compile(r"\\begin\{comment\}.*?\\end\{comment\}", re.DOTALL)
_CAPTION_RE = re.compile(r"\\caption\*?")
_LABEL_RE = re.compile(r"\\label\b")
_MULTICOLUMN_RE = re.compile(r"^\\multicolumn\b")
_MULTIROW_RE = re.compile(r"^\\multirow\b")
_RULE_COMMANDS_NO_ARG = (
    "toprule",
    "midrule",
    "bottomrule",
    "hline",
    "vline",
    "centering",
    "arraybackslash",
    "raggedright",
    "raggedleft",
)
_RULE_COMMANDS_OPT_ARG = ("addlinespace", "smallskip", "medskip", "bigskip")
_RULE_COMMANDS_WITH_BRACE = ("cline", "rowcolor", "noalign", "arrayrulecolor", "vspace", "hspace")
_WIDTH_ENV_NAMES = frozenset({"tabular*", "tabularx", "tabulary"})
_HLINE_SPACING_RE = re.compile(r"^\s*\[[^\]]*\]")


@dataclass(frozen=True)
class _CellSpec:
    raw_text: str
    inner_content: str
    col_span: int
    row_span: int


def strip_latex_comments(source: str) -> str:
    """Strip unescaped ``%`` line comments and ``comment`` environments."""
    without_envs = _COMMENT_ENV_RE.sub("", source)
    lines: list[str] = []
    for line in without_envs.splitlines():
        out_chars: list[str] = []
        idx = 0
        length = len(line)
        while idx < length:
            ch = line[idx]
            if ch == "\\" and idx + 1 < length:
                out_chars.append(line[idx : idx + 2])
                idx += 2
                continue
            if ch == "%":
                break
            out_chars.append(ch)
            idx += 1
        lines.append("".join(out_chars))
    return "\n".join(lines)


def _find_matching_env_end(source: str, env_name: str, body_start: int) -> tuple[int, int] | None:
    """Find matching ``\\end{env_name}`` accounting for nested environments."""
    escaped = re.escape(env_name)
    token_re = re.compile(rf"\\(begin|end)\{{{escaped}\}}")
    depth = 1
    for match in token_re.finditer(source, body_start):
        if match.group(1) == "begin":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return match.start(), match.end()
    return None


def _extract_command_braced_arg(text: str, pattern: re.Pattern[str]) -> str | None:
    for match in pattern.finditer(text):
        pos = _skip_optional_bracket(text, match.end())
        while pos < len(text) and text[pos].isspace():
            pos += 1
        group = _read_braced_group(text, pos)
        if group is not None:
            return group[0]
    return None


def _skip_tabular_preamble(source: str, env_name: str, pos: int) -> int:
    length = len(source)

    def skip_ws(p: int) -> int:
        while p < length and source[p].isspace():
            p += 1
        return p

    pos = skip_ws(pos)
    if env_name in _WIDTH_ENV_NAMES:
        width_group = _read_braced_group(source, pos)
        if width_group is not None:
            pos = width_group[1]
        pos = skip_ws(pos)

    pos = _skip_optional_bracket(source, pos)
    pos = skip_ws(pos)

    colspec = _read_braced_group(source, pos)
    if colspec is not None:
        pos = colspec[1]
    return pos


def _consume_leading_rules(text: str) -> tuple[str, bool, bool]:
    """Strip leading table rule/spacing commands.

    Returns ``(remaining_text, saw_midrule, saw_hline)``.
    """
    saw_midrule = False
    saw_hline = False
    idx = 0
    length = len(text)

    while idx < length:
        while idx < length and text[idx].isspace():
            idx += 1
        if idx >= length or text[idx] != "\\":
            break

        cmd_match = re.match(r"\\([a-zA-Z]+)", text[idx:])
        if cmd_match is None:
            break
        cmd = cmd_match.group(1)
        after = idx + cmd_match.end()

        if cmd == "midrule":
            saw_midrule = True
            idx = _skip_optional_bracket(text, after)
            continue
        if cmd == "hline":
            saw_hline = True
            idx = after
            continue
        if cmd in _RULE_COMMANDS_NO_ARG:
            idx = after
            continue
        if cmd in _RULE_COMMANDS_OPT_ARG:
            idx = _skip_optional_bracket(text, after)
            continue
        if cmd == "cmidrule":
            pos = _skip_optional_bracket(text, after)
            while pos < length and text[pos].isspace():
                pos += 1
            if pos < length and text[pos] == "(":
                close = text.find(")", pos + 1)
                if close != -1:
                    pos = close + 1
            while pos < length and text[pos].isspace():
                pos += 1
            group = _read_braced_group(text, pos)
            idx = group[1] if group is not None else pos
            continue
        if cmd == "specialrule":
            pos = after
            for _ in range(3):
                while pos < length and text[pos].isspace():
                    pos += 1
                group = _read_braced_group(text, pos)
                if group is None:
                    break
                pos = group[1]
            idx = pos
            continue
        if cmd in _RULE_COMMANDS_WITH_BRACE:
            pos = _skip_optional_bracket(text, after)
            while pos < length and text[pos].isspace():
                pos += 1
            group = _read_braced_group(text, pos)
            idx = group[1] if group is not None else after
            continue
        if cmd == "setlength":
            pos = after
            for _ in range(2):
                while pos < length and text[pos].isspace():
                    pos += 1
                group = _read_braced_group(text, pos)
                if group is None:
                    break
                pos = group[1]
            idx = pos
            continue
        break

    return text[idx:].strip(), saw_midrule, saw_hline


def _split_top_level_rows(body: str) -> list[tuple[str, bool, bool]]:
    """Split a tabular body on unescaped ``\\\\`` at brace depth 0.

    Returns list of ``(row_text, had_midrule_before, had_hline_before)``.
    """
    raw_chunks: list[str] = []
    start = 0
    idx = 0
    depth = 0
    length = len(body)

    while idx < length:
        ch = body[idx]
        if ch == "\\":
            if idx + 1 < length and body[idx + 1] == "\\" and depth == 0:
                raw_chunks.append(body[start:idx])
                idx += 2
                # Skip optional '*' and optional '[spacing]' after \\
                if idx < length and body[idx] == "*":
                    idx += 1
                opt_match = _HLINE_SPACING_RE.match(body[idx:])
                if opt_match is not None:
                    idx += opt_match.end()
                start = idx
                continue
            idx += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
        idx += 1

    tail = body[start:]
    if tail.strip():
        raw_chunks.append(tail)

    rows: list[tuple[str, bool, bool]] = []
    for chunk in raw_chunks:
        cleaned, saw_mid, saw_h = _consume_leading_rules(chunk)
        if not cleaned:
            continue
        rows.append((cleaned, saw_mid, saw_h))
    return rows


def _split_top_level_cells(row: str) -> list[str]:
    """Split a single LaTeX row on unescaped ``&`` at brace depth 0."""
    cells: list[str] = []
    start = 0
    idx = 0
    depth = 0
    length = len(row)

    while idx < length:
        ch = row[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
        elif ch == "&" and depth == 0:
            cells.append(row[start:idx].strip())
            start = idx + 1
        idx += 1

    cells.append(row[start:].strip())
    return cells


def _parse_span_count(token: str) -> int:
    cleaned = token.strip()
    try:
        value = int(cleaned)
    except ValueError:
        return 1
    return max(1, value)


def _unwrap_cell_spans(raw_cell: str) -> _CellSpec:
    """Parse ``\\multicolumn`` and ``\\multirow`` wrappers around a cell."""
    content = raw_cell.strip()
    col_span = 1
    row_span = 1

    # Loop handles both \multicolumn{...}{...}{\multirow{...}{...}{x}}
    # and \multirow{...}{...}{\multicolumn{...}{...}{x}}.
    for _ in range(4):
        stripped, _, _ = _consume_leading_rules(content)
        content = stripped
        mc_match = _MULTICOLUMN_RE.match(content)
        if mc_match is not None:
            pos = mc_match.end()
            while pos < len(content) and content[pos].isspace():
                pos += 1
            count_grp = _read_braced_group(content, pos)
            if count_grp is None:
                break
            col_span = max(col_span, _parse_span_count(count_grp[0]))
            pos = count_grp[1]
            while pos < len(content) and content[pos].isspace():
                pos += 1
            align_grp = _read_braced_group(content, pos)
            if align_grp is None:
                break
            pos = align_grp[1]
            while pos < len(content) and content[pos].isspace():
                pos += 1
            body_grp = _read_braced_group(content, pos)
            if body_grp is None:
                break
            content = body_grp[0].strip()
            continue

        mr_match = _MULTIROW_RE.match(content)
        if mr_match is not None:
            pos = _skip_optional_bracket(content, mr_match.end())
            while pos < len(content) and content[pos].isspace():
                pos += 1
            count_grp = _read_braced_group(content, pos)
            if count_grp is None:
                break
            row_span = max(row_span, _parse_span_count(count_grp[0]))
            pos = _skip_optional_bracket(content, count_grp[1])
            while pos < len(content) and content[pos].isspace():
                pos += 1
            width_grp = _read_braced_group(content, pos)
            if width_grp is None:
                break
            pos = _skip_optional_bracket(content, width_grp[1])
            while pos < len(content) and content[pos].isspace():
                pos += 1
            body_grp = _read_braced_group(content, pos)
            if body_grp is None:
                break
            content = body_grp[0].strip()
            continue

        break

    return _CellSpec(
        raw_text=raw_cell.strip(),
        inner_content=content,
        col_span=col_span,
        row_span=row_span,
    )


def _strip_trailing_rules_from_cell(cell_text: str) -> str:
    """Remove trailing ``\\hline``, ``\\bottomrule``, ``\\midrule`` attached to last cell."""
    pattern = re.compile(
        r"(?:\s*\\(?:bottomrule|midrule|toprule|hline|cline\{[^}]*\}|"
        r"cmidrule(?:\([^)]*\))?\{[^}]*\}|addlinespace(?:\[[^\]]*\])?))+\s*$"
    )
    return pattern.sub("", cell_text).strip()


def _parse_single_tabular(
    body: str,
    *,
    table_id: str,
    label: str | None,
    caption: str | None,
    source_file: str | None,
) -> ParsedTable | None:
    row_entries = _split_top_level_rows(body)
    if not row_entries:
        return None

    # Determine header boundary: prefer rows before the first \midrule.
    header_row_count = 0
    for idx, (_, saw_mid, _) in enumerate(row_entries):
        if saw_mid and idx > 0:
            header_row_count = idx
            break
    if header_row_count == 0:
        for idx, (_, _, saw_h) in enumerate(row_entries):
            if saw_h and idx > 0:
                header_row_count = idx
                break
    if header_row_count == 0:
        header_row_count = 1

    occupied: dict[tuple[int, int], tuple[str, str, int, int]] = {}
    grid_specs: list[list[tuple[str, str, int, int]]] = []
    max_cols = 0

    for row_idx, (row_text, _, _) in enumerate(row_entries):
        raw_cells = _split_top_level_cells(row_text)
        if raw_cells:
            raw_cells[-1] = _strip_trailing_rules_from_cell(raw_cells[-1])
        row_slots: list[tuple[str, str, int, int]] = []
        col_idx = 0

        def advance_occupied(r: int, c: int, slots: list[tuple[str, str, int, int]]) -> int:
            while (r, c) in occupied:
                slots.append(occupied.pop((r, c)))
                c += 1
            return c

        for raw_cell in raw_cells:
            spec = _unwrap_cell_spans(raw_cell)
            if not spec.inner_content and (row_idx, col_idx) in occupied:
                row_slots.append(occupied.pop((row_idx, col_idx)))
                col_idx += 1
                continue

            col_idx = advance_occupied(row_idx, col_idx, row_slots)

            for c_off in range(spec.col_span):
                is_anchor = c_off == 0
                c_span = spec.col_span if is_anchor else 1
                r_span = spec.row_span if is_anchor else 1
                row_slots.append((spec.raw_text, spec.inner_content, r_span, c_span))

                for r_off in range(1, spec.row_span):
                    occupied[(row_idx + r_off, col_idx + c_off)] = (
                        spec.raw_text,
                        spec.inner_content,
                        1,
                        1,
                    )
            col_idx += spec.col_span

        # Drain any trailing multirow slots on this row.
        while (row_idx, col_idx) in occupied:
            row_slots.append(occupied.pop((row_idx, col_idx)))
            col_idx += 1

        max_cols = max(max_cols, len(row_slots))
        grid_specs.append(row_slots)

    # Flush remaining multirow entries if needed to avoid silent loss.
    rows: list[list[TableCell]] = []
    for row_idx, row_slots in enumerate(grid_specs):
        is_header_row = row_idx < header_row_count
        padded = list(row_slots)
        while len(padded) < max_cols:
            padded.append(("", "", 1, 1))

        row_cells: list[TableCell] = []
        for col_idx, (raw_text, inner_content, r_span, c_span) in enumerate(padded):
            parsed = parse_cell_value(inner_content)
            # Keep exact verbatim cell raw text (including \textbf, \multicolumn, etc.).
            provenance = CellProvenance(
                table_label=label,
                row=row_idx,
                column=col_idx,
                raw_text=raw_text,
                source_kind="latex",
                page=None,
            )
            row_cells.append(
                TableCell(
                    value=parsed.value,
                    std=parsed.std,
                    is_percent=parsed.is_percent,
                    is_bold=parsed.is_bold,
                    reported_resolution=parsed.reported_resolution,
                    text=parsed.text,
                    provenance=provenance,
                    row_span=r_span,
                    col_span=c_span,
                    is_header=is_header_row,
                    confidence=LATEX_DEFAULT_CONFIDENCE,
                )
            )
        rows.append(row_cells)

    column_headers = [[cell.text for cell in row] for row in rows[:header_row_count]]
    row_headers = [row[0].text if row else "" for row in rows[header_row_count:]]

    return ParsedTable(
        table_id=table_id,
        label=label,
        caption=caption,
        column_headers=column_headers,
        row_headers=row_headers,
        rows=rows,
        source_kind="latex",
        confidence=LATEX_DEFAULT_CONFIDENCE,
        page=None,
        source_file=source_file,
        header_row_count=header_row_count,
    )


def parse_latex_tables(source: str, *, source_file: str | None = None) -> list[ParsedTable]:
    """Parse all LaTeX tables from ``source`` into :class:`ParsedTable` grids.

    Handles ``table``/``table*`` floats (extracting ``\\caption`` and ``\\label``),
    standalone ``tabular``/``tabular*``/``tabularx``/``tabulary`` environments,
    ``\\multicolumn``, ``\\multirow``, bold markers, percents, ``\\pm``, citations,
    and comments. Never executes anything from LaTeX input.
    """
    cleaned_source = strip_latex_comments(source)
    tables: list[ParsedTable] = []
    consumed_ranges: list[tuple[int, int]] = []
    counter = 0

    for table_match in _BEGIN_TABLE_RE.finditer(cleaned_source):
        env_name = table_match.group(1)
        body_start = table_match.end()
        end_info = _find_matching_env_end(cleaned_source, env_name, body_start)
        if end_info is None:
            continue
        body_end, full_end = end_info
        consumed_ranges.append((table_match.start(), full_end))
        table_block = cleaned_source[body_start:body_end]

        raw_caption = _extract_command_braced_arg(table_block, _CAPTION_RE)
        caption = clean_cell_text(raw_caption)[0] if raw_caption is not None else None
        raw_label = _extract_command_braced_arg(table_block, _LABEL_RE)
        label = raw_label.strip() if raw_label is not None else None

        for tab_match in _BEGIN_TABULAR_RE.finditer(table_block):
            tab_env = tab_match.group(1)
            tab_body_start = _skip_tabular_preamble(table_block, tab_env, tab_match.end())
            tab_end = _find_matching_env_end(table_block, tab_env, tab_body_start)
            if tab_end is None:
                continue
            tab_body = table_block[tab_body_start : tab_end[0]]
            counter += 1
            table_id = label or f"table_{counter}"
            parsed_table = _parse_single_tabular(
                tab_body,
                table_id=table_id,
                label=label,
                caption=caption,
                source_file=source_file,
            )
            if parsed_table is not None:
                tables.append(parsed_table)

    # Also parse standalone tabular environments outside table floats.
    for tab_match in _BEGIN_TABULAR_RE.finditer(cleaned_source):
        pos = tab_match.start()
        if any(start <= pos < end for start, end in consumed_ranges):
            continue
        tab_env = tab_match.group(1)
        tab_body_start = _skip_tabular_preamble(cleaned_source, tab_env, tab_match.end())
        tab_end = _find_matching_env_end(cleaned_source, tab_env, tab_body_start)
        if tab_end is None:
            continue
        tab_body = cleaned_source[tab_body_start : tab_end[0]]
        counter += 1
        table_id = f"table_{counter}"
        parsed_table = _parse_single_tabular(
            tab_body,
            table_id=table_id,
            label=None,
            caption=None,
            source_file=source_file,
        )
        if parsed_table is not None:
            tables.append(parsed_table)

    return tables
