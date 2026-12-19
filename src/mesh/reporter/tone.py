"""Tone linter ensuring constructive, non-accusatory wording in templates and rules."""

from __future__ import annotations

import re
from pathlib import Path

from mesh.reporter.rules import all_rule_texts

DEFAULT_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

BANNED_WORDS: tuple[str, ...] = (
    "fraud",
    "fraudulent",
    "fake",
    "lie",
    "lies",
    "lied",
    "lying",
    "wrong",
    "cheat",
    "cheated",
    "cheating",
    "bogus",
    "falsified",
    "falsify",
    "incompetent",
    "dishonest",
    "fabricate",
    "fabricated",
    "scam",
    "deceptive",
)

_BANNED_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(word) for word in BANNED_WORDS) + r")\b",
    re.IGNORECASE,
)


def find_banned_words(text: str) -> list[str]:
    """Return sorted unique banned words found in text using word-boundary matching."""
    found = {match.group(1).lower() for match in _BANNED_PATTERN.finditer(text)}
    return sorted(found)


def lint_reporter_assets(templates_dir: Path | None = None) -> list[str]:
    """Scan all Jinja2 templates and rule engine strings for banned words.

    Returns a list of violation messages (empty list means all checks passed).
    """
    target_dir = templates_dir if templates_dir is not None else DEFAULT_TEMPLATES_DIR
    violations: list[str] = []

    if target_dir.is_dir():
        for template_path in sorted(target_dir.glob("*.j2")):
            content = template_path.read_text(encoding="utf-8")
            hits = find_banned_words(content)
            if hits:
                violations.append(
                    f"template:{template_path.name} contains banned word(s): {', '.join(hits)}"
                )

    for label, text in all_rule_texts():
        hits = find_banned_words(text)
        if hits:
            violations.append(f"{label} contains banned word(s): {', '.join(hits)}")

    return violations
