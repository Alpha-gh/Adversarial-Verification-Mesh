"""Safe LaTeX/PDF cell cleaning, numeric value parsing, and resolution detection."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from mesh.ingest.models import ParsedCellValue

_BOLD_COMMANDS = frozenset({"textbf", "mathbf", "bm", "boldsymbol"})
_UNWRAP_COMMANDS = frozenset(
    {
        "textbf",
        "mathbf",
        "bm",
        "boldsymbol",
        "textit",
        "emph",
        "text",
        "textrm",
        "textsf",
        "texttt",
        "textup",
        "textnormal",
        "mathrm",
        "mathit",
        "mathsf",
        "mathtt",
        "underline",
        "mbox",
        "hbox",
        "centering",
        "makecell",
        "shortstack",
    }
)
_DROP_ARG_COMMANDS = frozenset(
    {
        "cite",
        "citep",
        "citet",
        "citealt",
        "citealp",
        "citeauthor",
        "citeyear",
        "ref",
        "eqref",
        "pageref",
        "label",
        "footnote",
        "footnotemark",
        "textsuperscript",
        "cellcolor",
        "rowcolor",
        "color",
        "textcolor",
    }
)

_NUMBER_TOKEN = (
    r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?"
    r"|[+-]?\.\d+(?:[eE][+-]?\d+)?"
)
_VALUE_WITH_PM_RE = re.compile(
    rf"^\s*(?P<val>{_NUMBER_TOKEN})\s*(?P<pct1>%)?"
    rf"(?:\s*(?:±|\(\s*\+/-\s*\))\s*(?P<std>{_NUMBER_TOKEN})\s*(?P<pct2>%)?)?\s*$"
)
_NON_NUMERIC_PLACEHOLDERS = frozenset(
    {"", "-", "--", "---", "\u2014", "\u2013", "n/a", "na", "nan", "none"}
)
_CITATION_BRACKET_RE = re.compile(r"(?:\s*\[\s*\d+(?:\s*[,\u2013\-]\s*\d+)*\s*\])+$")
_SUPERSCRIPT_RE = re.compile(r"\^(?:\{[^}]*\}|[\\a-zA-Z*†‡§¶]+)")
_FONT_SWITCH_BOLD_RE = re.compile(r"\\(?:bf|bfseries)\b")
_LATEX_WS_RE = re.compile(r"\s+")
_PROTECTED_COMMAND_RE = re.compile(r"\\([a-zA-Z]+)\*?")
_COLOR_DROP_FIRST_ARG = frozenset({"cellcolor", "rowcolor", "color"})


def _read_braced_group(text: str, start: int) -> tuple[str, int] | None:
    """Read a balanced ``{...}`` group starting at index ``start``.

    Returns ``(inner_content, end_index_exclusive)`` or ``None`` if not a brace group.
    """
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    idx = start
    while idx < len(text):
        ch = text[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1 : idx], idx + 1
        idx += 1
    return None


def _skip_optional_bracket(text: str, start: int) -> int:
    idx = start
    while idx < len(text) and text[idx].isspace():
        idx += 1
    if idx < len(text) and text[idx] == "[":
        depth = 0
        while idx < len(text):
            ch = text[idx]
            if ch == "\\":
                idx += 2
                continue
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    return idx + 1
            idx += 1
    return start


def _strip_latex_commands(raw: str) -> tuple[str, bool]:
    """Safely strip LaTeX formatting and citation noise while tracking bold markers."""
    is_bold = bool(_FONT_SWITCH_BOLD_RE.search(raw))
    out: list[str] = []
    idx = 0
    length = len(raw)

    while idx < length:
        ch = raw[idx]
        if ch == "\\":
            if idx + 1 < length:
                nxt = raw[idx + 1]
                if nxt == "%":
                    out.append("%")
                    idx += 2
                    continue
                if nxt in {"_", "&", "#", "$"}:
                    out.append(nxt)
                    idx += 2
                    continue
                if nxt == "\\":
                    out.append(" ")
                    idx += 2
                    continue
                if nxt in {",", ";", ":", "!", " "}:
                    out.append(" ")
                    idx += 2
                    continue
            cmd_match = _PROTECTED_COMMAND_RE.match(raw, idx)
            if cmd_match is not None:
                cmd = cmd_match.group(1)
                after_cmd = cmd_match.end()
                if cmd in {"pm", "mp"}:
                    out.append("±" if cmd == "pm" else "∓")
                    idx = after_cmd
                    continue
                if cmd in {"times", "cdot"}:
                    out.append("\u00d7")
                    idx = after_cmd
                    continue
                if cmd in {"sim", "approx"}:
                    out.append("~")
                    idx = after_cmd
                    continue
                if cmd in {"bf", "bfseries"}:
                    is_bold = True
                    idx = after_cmd
                    continue
                if cmd in {"dagger", "ddagger", "ast", "star", "S", "P"}:
                    idx = after_cmd
                    continue
                if cmd in {"footnotesize", "scriptsize", "small", "normalsize", "tiny", "large"}:
                    idx = after_cmd
                    continue
                if cmd == "textcolor":
                    # \textcolor[model]{color}{text} -> keep {text}
                    pos = _skip_optional_bracket(raw, after_cmd)
                    while pos < length and raw[pos].isspace():
                        pos += 1
                    first = _read_braced_group(raw, pos)
                    if first is not None:
                        _, pos = first
                        while pos < length and raw[pos].isspace():
                            pos += 1
                        second = _read_braced_group(raw, pos)
                        if second is not None:
                            inner, end_pos = second
                            sub_text, sub_bold = _strip_latex_commands(inner)
                            is_bold = is_bold or sub_bold
                            out.append(sub_text)
                            idx = end_pos
                            continue
                    idx = after_cmd
                    continue
                if cmd in _COLOR_DROP_FIRST_ARG:
                    pos = _skip_optional_bracket(raw, after_cmd)
                    while pos < length and raw[pos].isspace():
                        pos += 1
                    first = _read_braced_group(raw, pos)
                    idx = first[1] if first is not None else after_cmd
                    continue
                if cmd in _DROP_ARG_COMMANDS:
                    pos = _skip_optional_bracket(raw, after_cmd)
                    pos = _skip_optional_bracket(raw, pos)
                    while pos < length and raw[pos].isspace():
                        pos += 1
                    group = _read_braced_group(raw, pos)
                    idx = group[1] if group is not None else after_cmd
                    continue
                if cmd in _UNWRAP_COMMANDS:
                    if cmd in _BOLD_COMMANDS:
                        is_bold = True
                    pos = _skip_optional_bracket(raw, after_cmd)
                    while pos < length and raw[pos].isspace():
                        pos += 1
                    group = _read_braced_group(raw, pos)
                    if group is not None:
                        inner, end_pos = group
                        sub_text, sub_bold = _strip_latex_commands(inner)
                        is_bold = is_bold or sub_bold
                        out.append(sub_text)
                        idx = end_pos
                        continue
                    idx = after_cmd
                    continue
                # Unknown command: skip command token without executing anything.
                idx = after_cmd
                continue
            idx += 1
            continue

        if ch in {"$", "{", "}"}:
            idx += 1
            continue

        out.append(ch)
        idx += 1

    text = "".join(out)
    text = text.replace("\u2212", "-").replace("\u2013", "-").replace("~", " ")
    text = text.replace("`", "")
    text = _SUPERSCRIPT_RE.sub("", text)
    text = _CITATION_BRACKET_RE.sub("", text)
    text = _LATEX_WS_RE.sub(" ", text).strip()
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    return text, is_bold


def clean_cell_text(raw_text: str) -> tuple[str, bool]:
    """Return ``(cleaned_text, is_bold)`` for a raw LaTeX or PDF table cell."""
    return _strip_latex_commands(raw_text)


def detect_resolution(number_token: str) -> float | None:
    """Detect reported numeric resolution from the original printed token string.

    Preserves trailing zeros:
    - ``"91.2"`` -> ``0.1``
    - ``"91.20"`` -> ``0.01``
    - ``"42"`` -> ``1.0``
    - ``"0.005"`` -> ``0.001``
    - ``"1.25e-2"`` -> ``0.0001``
    """
    cleaned = number_token.strip().replace(",", "").replace(" ", "")
    if not cleaned:
        return None
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    tuple_exp = dec.as_tuple().exponent
    if not isinstance(tuple_exp, int):
        return None
    if tuple_exp >= 0:
        return 1.0
    return float(Decimal(10) ** tuple_exp)


def _to_float(number_token: str) -> float | None:
    cleaned = number_token.strip().replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_cell_value(raw_text: str, *, force_bold: bool = False) -> ParsedCellValue:
    """Parse a raw table cell string into value, std, percent, bold, and resolution."""
    cleaned, detected_bold = clean_cell_text(raw_text)
    is_bold = force_bold or detected_bold

    # Strip trailing footnote markers like *, †, ‡ after numbers
    candidate = re.sub(r"[\*†‡§¶]+$", "", cleaned).strip()
    # Normalize spaced minus sign like "- 1.2" to "-1.2"
    candidate = re.sub(r"^-\s+(\d)", r"-\1", candidate)

    if candidate.lower() in _NON_NUMERIC_PLACEHOLDERS:
        return ParsedCellValue(
            value=None,
            std=None,
            is_percent=False,
            is_bold=is_bold,
            reported_resolution=None,
            text=cleaned,
            raw_text=raw_text,
        )

    match = _VALUE_WITH_PM_RE.match(candidate)
    if match is None:
        # Handle arrow/annotation prefixes or trailing parenthetical notes only when clear.
        no_parens = re.sub(r"\s*\([^()]*\)\s*$", "", candidate).strip()
        if no_parens and no_parens != candidate:
            match = _VALUE_WITH_PM_RE.match(no_parens)
        if match is None:
            return ParsedCellValue(
                value=None,
                std=None,
                is_percent=False,
                is_bold=is_bold,
                reported_resolution=None,
                text=cleaned,
                raw_text=raw_text,
            )

    val_token = match.group("val")
    std_token = match.group("std")
    is_percent = bool(match.group("pct1") or match.group("pct2"))
    value = _to_float(val_token)
    std = _to_float(std_token) if std_token is not None else None
    resolution = detect_resolution(val_token)

    return ParsedCellValue(
        value=value,
        std=std,
        is_percent=is_percent,
        is_bold=is_bold,
        reported_resolution=resolution,
        text=cleaned,
        raw_text=raw_text,
    )
