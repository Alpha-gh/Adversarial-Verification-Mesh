"""Stage 3 deterministic reporter package."""

from mesh.reporter.engine import (
    TEMPLATES_DIR,
    TEXT_STATEMENTS_FILENAME,
    MeshReporter,
    extract_claim_sections,
    format_source_line,
    inject_added_deps_header,
    inject_history_section,
    inject_source_header,
    inject_text_statements_from_file,
    inject_text_statements_section,
    load_text_statements,
    load_text_statements_payload,
)
from mesh.reporter.issue_formatter import format_github_issue_draft
from mesh.reporter.rules import SIGNATURE_RULES, HypothesisRule, all_rule_texts, evaluate_hypotheses
from mesh.reporter.tone import BANNED_WORDS, find_banned_words, lint_reporter_assets

__all__ = [
    "BANNED_WORDS",
    "SIGNATURE_RULES",
    "TEMPLATES_DIR",
    "TEXT_STATEMENTS_FILENAME",
    "HypothesisRule",
    "MeshReporter",
    "all_rule_texts",
    "evaluate_hypotheses",
    "extract_claim_sections",
    "find_banned_words",
    "format_github_issue_draft",
    "format_source_line",
    "inject_added_deps_header",
    "inject_history_section",
    "inject_source_header",
    "inject_text_statements_from_file",
    "inject_text_statements_section",
    "lint_reporter_assets",
    "load_text_statements",
    "load_text_statements_payload",
]
