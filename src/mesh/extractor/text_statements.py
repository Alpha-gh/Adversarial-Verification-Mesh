"""Deterministic scanner for numeric/metric statements in paper text (side file only)."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

TEXT_STATEMENTS_FILENAME = "text_statements.json"
MAX_TEXT_STATEMENTS = 15
MAX_TEXT_STATEMENT_CHARS = 300

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_SENTENCE_SPLIT_RE = re.compile(
    r"(?<!\bFig)(?<!\bTab)(?<!\bEq)(?<!\bSec)(?<!\bRef)(?<!\bal)(?<!\bvs)"
    r"(?<!\be\.g)(?<!\bi\.e)(?<=[.!?])\s+(?!\d)"
)
_NUMBER_OR_PERCENT_RE = re.compile(r"\b\d+(?:\.\d+)?%?")
_METRIC_WORD_RE = re.compile(
    r"\b(?:accuracy|f1|precision|recall|error|auc|speedup|improves|outperforms|reduces)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TextStatement:
    """Single verbatim sentence/quote extracted from paper text (side file only)."""

    text: str
    page: int | None
    kind: str | None = None

    def to_dict(self) -> dict[str, str | int | None]:
        out: dict[str, str | int | None] = {
            "quote": self.text,
            "text": self.text,
            "page": self.page,
        }
        if self.kind is not None:
            out["kind"] = self.kind
        return out


def _clean_text(raw: str) -> str:
    stripped = _CONTROL_CHARS_RE.sub(" ", raw)
    return " ".join(stripped.split())


def _is_metric_statement(sentence: str) -> bool:
    return bool(_NUMBER_OR_PERCENT_RE.search(sentence) and _METRIC_WORD_RE.search(sentence))


def scan_text_for_text_statements(
    text: str,
    *,
    page: int | None = None,
    max_items: int = MAX_TEXT_STATEMENTS,
    max_chars: int = MAX_TEXT_STATEMENT_CHARS,
) -> list[TextStatement]:
    """Scan a single block of paper text for numeric + metric-word sentences."""
    if not text or max_items <= 0 or max_chars <= 0:
        return []
    cleaned_block = _clean_text(text)
    if not cleaned_block:
        return []

    found: list[TextStatement] = []
    seen: set[str] = set()
    for raw_sentence in _SENTENCE_SPLIT_RE.split(cleaned_block):
        sentence = _clean_text(raw_sentence)
        if not sentence or not _is_metric_statement(sentence):
            continue
        truncated = sentence[:max_chars]
        if truncated in seen:
            continue
        seen.add(truncated)
        found.append(TextStatement(text=truncated, page=page))
        if len(found) >= max_items:
            break
    return found


def scan_pages_for_text_statements(
    pages: Sequence[str],
    *,
    max_items: int = MAX_TEXT_STATEMENTS,
    max_chars: int = MAX_TEXT_STATEMENT_CHARS,
) -> list[TextStatement]:
    """Scan 1-indexed page texts in order, deduplicating and capping at ``max_items``."""
    if max_items <= 0 or max_chars <= 0:
        return []

    found: list[TextStatement] = []
    seen: set[str] = set()
    for page_num, page_text in enumerate(pages, start=1):
        remaining = max_items - len(found)
        if remaining <= 0:
            break
        for stmt in scan_text_for_text_statements(
            page_text,
            page=page_num,
            max_items=max_items,
            max_chars=max_chars,
        ):
            if stmt.text in seen:
                continue
            seen.add(stmt.text)
            found.append(stmt)
            if len(found) >= max_items:
                break
    return found


def scan_pdf_text_statements(
    pdf_path: Path,
    *,
    fallback_full_text: str = "",
    max_items: int = MAX_TEXT_STATEMENTS,
    max_chars: int = MAX_TEXT_STATEMENT_CHARS,
) -> list[TextStatement]:
    """Extract per-page text statements from a PDF without executing any code."""
    pages: list[str] = []
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(pdf_path))
        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                pages.append("")
    except Exception:
        pages = []

    if any(p.strip() for p in pages):
        return scan_pages_for_text_statements(pages, max_items=max_items, max_chars=max_chars)
    if fallback_full_text.strip():
        return scan_text_for_text_statements(
            fallback_full_text,
            page=None,
            max_items=max_items,
            max_chars=max_chars,
        )
    return []


def write_text_statements(path: Path, statements: Sequence[TextStatement]) -> Path:
    """Persist scanned text statements to ``runs/<job_id>/text_statements.json``."""
    payload = {"statements": [stmt.to_dict() for stmt in statements[:MAX_TEXT_STATEMENTS]]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def load_text_statements(path: Path) -> list[TextStatement]:
    """Load text statements from disk; returns an empty list if absent or invalid."""
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = raw.get("statements") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []

    statements: list[TextStatement] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        raw_text = entry.get("quote") if isinstance(entry.get("quote"), str) else entry.get("text")
        if not isinstance(raw_text, str):
            continue
        cleaned = _clean_text(raw_text)[:MAX_TEXT_STATEMENT_CHARS]
        if not cleaned:
            continue
        raw_page = entry.get("page")
        page = raw_page if isinstance(raw_page, int) and not isinstance(raw_page, bool) else None
        raw_kind = entry.get("kind")
        kind = raw_kind if isinstance(raw_kind, str) and raw_kind.strip() else None
        statements.append(TextStatement(text=cleaned, page=page, kind=kind))
        if len(statements) >= MAX_TEXT_STATEMENTS:
            break
    return statements
