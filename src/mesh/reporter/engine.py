"""Deterministic Stage 3 reporter powered by Jinja2 templates and rule engine."""

from __future__ import annotations

import html
import json
import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from mesh.contracts import Claim, ClaimsFile, Verdict, VerdictKind, VerdictsFile
from mesh.reporter.rules import HypothesisRule, evaluate_hypotheses

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
TEXT_STATEMENTS_FILENAME = "text_statements.json"
MAX_TEXT_STATEMENTS = 15
MAX_TEXT_STATEMENT_CHARS = 300
_PDF_SHA_RE = re.compile(r"sha256=([0-9a-fA-F]{12,64})")
_SKIPPED_ID_RE = re.compile(r"#skipped\.(\d+)$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_CLAIMS_HEADING = "## Claims & Verdicts"


@dataclass(frozen=True)
class _ReportEntry:
    verdict: Verdict
    claim: Claim | None
    skipped_hint: str | None
    reported_display: str
    measured_display: str
    measured_runs_display: str
    delta_display: str
    seed_display: str
    commands_display: list[str]
    packages_display: str
    log_excerpt: str
    hypotheses: list[HypothesisRule]


def _unit_label(claim: Claim | None) -> str:
    if claim is None:
        return "fraction"
    return claim.paper_ref.cell_unit


def _format_metric(value: float | None, claim: Claim | None, *, signed: bool = False) -> str:
    if value is None:
        return "n/a"
    fmt = f"{value:+.4f}" if signed else f"{value:.4f}"
    unit = _unit_label(claim)
    if unit == "percent":
        pp = value * 100.0
        pp_fmt = f"{pp:+.2f}" if signed else f"{pp:.2f}"
        suffix = "percentage points" if signed else "%"
        return f"{fmt} ({pp_fmt} {suffix})"
    return f"{fmt} ({unit})"


def _format_log_excerpt(verdict: Verdict) -> str:
    parts: list[str] = []
    if verdict.runs:
        first = verdict.runs[0]
        peak_mem_text = f"{first.peak_mem_mb:.1f}MB" if first.peak_mem_mb > 0.0 else "not recorded"
        parts.append(
            f"exit={first.exit_code}, wall={first.wall_s:.1f}s, "
            f"peak_mem={peak_mem_text}, log={first.log_uri}"
        )
    if verdict.traceback:
        first_line = verdict.traceback.strip().splitlines()[0]
        parts.append(f"traceback_preview={first_line}")
    return "; ".join(parts) if parts else "no run log recorded"


def _skipped_hint_for(verdict: Verdict, claims_file: ClaimsFile) -> str | None:
    match = _SKIPPED_ID_RE.search(verdict.claim_id)
    if match is None:
        return None
    idx = int(match.group(1))
    if 0 <= idx < len(claims_file.skipped):
        return claims_file.skipped[idx].hint
    return None


def _build_entry(
    verdict: Verdict,
    claim_by_id: dict[str, Claim],
    claims_file: ClaimsFile,
) -> _ReportEntry:
    claim = claim_by_id.get(verdict.claim_id)
    packages_sorted = sorted(verdict.env.packages.items())
    packages_display = (
        ", ".join(f"{name}=={ver}" for name, ver in packages_sorted) if packages_sorted else "none"
    )
    commands_display = [" ".join(shlex.quote(arg) for arg in argv) for argv in verdict.commands_run]
    measured_runs_display = ", ".join(f"{val:.4f}" for val in verdict.measured_runs)
    return _ReportEntry(
        verdict=verdict,
        claim=claim,
        skipped_hint=_skipped_hint_for(verdict, claims_file),
        reported_display=_format_metric(verdict.reported, claim),
        measured_display=_format_metric(verdict.measured_agg, claim),
        measured_runs_display=measured_runs_display,
        delta_display=_format_metric(verdict.delta, claim, signed=True),
        seed_display=str(verdict.seed) if verdict.seed is not None else "none",
        commands_display=commands_display,
        packages_display=packages_display,
        log_excerpt=_format_log_excerpt(verdict),
        hypotheses=evaluate_hypotheses(verdict, claim),
    )


def _summarize_verdicts(verdicts: list[Verdict]) -> dict[str, int]:
    counts = {kind.value: 0 for kind in VerdictKind}
    for verdict in verdicts:
        counts[verdict.verdict.value] += 1
    return counts


class MeshReporter:
    """Deterministic Stage 3 Reporter rendering Markdown and static HTML reports."""

    def __init__(self, templates_dir: Path = TEMPLATES_DIR) -> None:
        self._templates_dir = templates_dir
        self._env = Environment(
            loader=FileSystemLoader(str(templates_dir)),
            autoescape=select_autoescape(["html", "j2"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        # Keep Markdown template unescaped while autoescaping HTML template.
        self._md_env = Environment(
            loader=FileSystemLoader(str(templates_dir)),
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def render(self, claims_file: ClaimsFile, verdicts_file: VerdictsFile) -> dict[str, str]:
        """Render deterministic report.md and report.html solely from contracts."""
        claim_by_id = {claim.claim_id: claim for claim in claims_file.claims}
        entries = [
            _build_entry(verdict, claim_by_id, claims_file) for verdict in verdicts_file.verdicts
        ]
        context = {
            "paper": claims_file.paper,
            "repo": claims_file.repo,
            "summary": _summarize_verdicts(verdicts_file.verdicts),
            "entries": entries,
        }
        md_content = self._md_env.get_template("report.md.j2").render(**context).rstrip() + "\n"
        html_content = self._env.get_template("report.html.j2").render(**context).rstrip() + "\n"
        return {
            "report.md": md_content,
            "report.html": html_content,
        }


def format_source_line(
    *,
    arxiv_url: str,
    arxiv_id: str,
    trace_events: list[dict[str, str | None]],
) -> str:
    """Format a single header line identifying URL or uploaded PDF SHA-256 (never a path)."""
    for event in trace_events:
        detail = event.get("detail") or ""
        if "stored input PDF" in detail:
            match = _PDF_SHA_RE.search(detail)
            if match is not None:
                short_sha = match.group(1)[:12]
                return (
                    f"Source: uploaded PDF (sha256 {short_sha}...), identified as arXiv {arxiv_id}"
                )
            return f"Source: uploaded PDF, identified as arXiv {arxiv_id}"
    return f"Source: arXiv URL {arxiv_url}, identified as arXiv {arxiv_id}"


def inject_added_deps_header(
    rendered: dict[str, str],
    added_dependencies: list[str],
    added_versions: dict[str, str],
) -> dict[str, str]:
    """Insert a 'run with added dependencies' provenance line into report.md and report.html."""
    if not added_dependencies:
        return rendered

    entries: list[str] = []
    for spec in added_dependencies:
        pkg_key = re.sub(r"[-_.]+", "-", spec.split("==", 1)[0]).lower().strip()
        ver = added_versions.get(pkg_key) or added_versions.get(spec.split("==", 1)[0])
        if ver:
            entries.append(f"{spec.split('==', 1)[0]}=={ver}")
        else:
            entries.append(f"{spec} (requested; installed version not recorded)")
    joined = ", ".join(entries)
    label = f"Run with added dependencies: {joined}"

    out = dict(rendered)
    if "report.md" in out:
        md = out["report.md"]
        marker = "\n- **Verdict summary**:"
        if marker in md:
            out["report.md"] = md.replace(marker, f"\n- **{label}**{marker}", 1)
        else:
            out["report.md"] = f"- **{label}**\n\n" + md

    if "report.html" in out:
        escaped = html.escape(joined)
        block = (
            f'  <p class="meta"><strong>Run with added dependencies:</strong> '
            f"<code>{escaped}</code></p>\n"
        )
        page = out["report.html"]
        anchor = '  <div class="summary">'
        if anchor in page:
            out["report.html"] = page.replace(anchor, f"{block}{anchor}", 1)
        else:
            out["report.html"] = page.replace("<body>\n", f"<body>\n{block}", 1)
    return out


def inject_source_header(rendered: dict[str, str], source_line: str) -> dict[str, str]:
    """Insert a one-line Source header into rendered report.md and report.html."""
    updated = dict(rendered)

    if "report.md" in updated:
        md = updated["report.md"]
        marker = "\n- **Paper**:"
        idx = md.find(marker)
        if idx != -1:
            line_end = md.find("\n", idx + 1)
            if line_end != -1:
                updated["report.md"] = (
                    f"{md[:line_end]}\n- **{source_line.split(':', 1)[0]}**:"
                    f"{source_line.split(':', 1)[1]}{md[line_end:]}"
                )
        else:
            updated["report.md"] = f"- {source_line}\n\n{md}"

    if "report.html" in updated:
        doc = updated["report.html"]
        escaped = html.escape(source_line)
        marker_html = "</h1>\n"
        idx_h = doc.find(marker_html)
        if idx_h != -1:
            insert_at = idx_h + len(marker_html)
            updated["report.html"] = (
                f'{doc[:insert_at]}  <p class="source">{escaped}</p>\n{doc[insert_at:]}'
            )

    return updated


def extract_claim_sections(markdown: str) -> str:
    """Return the claim/verdict body section starting at '## Claims & Verdicts'."""
    idx = markdown.find(_CLAIMS_HEADING)
    if idx == -1:
        return markdown
    return markdown[idx:]


def inject_history_section(
    rendered: dict[str, str],
    history_by_claim: dict[str, list[dict[str, str]]],
    *,
    templates_dir: Path = TEMPLATES_DIR,
) -> dict[str, str]:
    """Append a deterministic History section comparing original and overlay verdicts."""
    if not history_by_claim:
        return rendered

    updated = dict(rendered)
    md_env = Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    html_env = Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )

    if "report.md" in updated:
        history_md = md_env.get_template("history.md.j2").render(history_by_claim=history_by_claim)
        updated["report.md"] = updated["report.md"].rstrip() + "\n\n" + history_md.strip() + "\n"

    if "report.html" in updated:
        history_html = html_env.get_template("history.html.j2").render(
            history_by_claim=history_by_claim
        )
        doc = updated["report.html"]
        closing = "</body>"
        idx = doc.rfind(closing)
        if idx != -1:
            updated["report.html"] = f"{doc[:idx]}{history_html.strip()}\n{doc[idx:]}"
        else:
            updated["report.html"] = f"{doc}\n{history_html.strip()}\n"

    return updated


def _normalize_text_statement_items(
    items: Sequence[Mapping[str, Any]],
) -> list[dict[str, str | int | None]]:
    cleaned_items: list[dict[str, str | int | None]] = []
    for entry in items:
        raw_text = entry.get("quote") if isinstance(entry.get("quote"), str) else entry.get("text")
        if not isinstance(raw_text, str):
            continue
        text = " ".join(_CONTROL_CHARS_RE.sub(" ", raw_text).split())[:MAX_TEXT_STATEMENT_CHARS]
        if not text:
            continue
        raw_page = entry.get("page")
        page = raw_page if isinstance(raw_page, int) and not isinstance(raw_page, bool) else None
        raw_kind = entry.get("kind")
        kind = (
            " ".join(_CONTROL_CHARS_RE.sub(" ", raw_kind).split())
            if isinstance(raw_kind, str) and raw_kind.strip()
            else None
        )
        cleaned_items.append({"text": text, "page": page, "kind": kind})
        if len(cleaned_items) >= MAX_TEXT_STATEMENTS:
            break
    return cleaned_items


_TEXT_STATEMENTS_MD_HEADING = "## What the paper claims (stated in text, not checked)"
_TEXT_STATEMENTS_HTML_RE = re.compile(
    r'<section class="card text-statements">.*?</section>\n?',
    re.DOTALL,
)


def _clean_line(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(_CONTROL_CHARS_RE.sub(" ", raw).split())
    return cleaned or None


def load_text_statements_payload(
    path: Path,
) -> tuple[list[dict[str, str | int | None]], str | None] | None:
    """Load statements and optional fallback note; return None if side file is absent/invalid."""
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    items = raw.get("statements")
    if not isinstance(items, list):
        return None
    dict_items = [entry for entry in items if isinstance(entry, dict)]
    normalized = _normalize_text_statement_items(dict_items)
    note = _clean_line(raw.get("note"))
    return normalized, note


def load_text_statements_metadata(path: Path) -> dict[str, Any] | None:
    """Load full side-file payload including reason and diagnostic counts."""
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    items = raw.get("statements")
    if not isinstance(items, list):
        return None
    dict_items = [entry for entry in items if isinstance(entry, dict)]
    normalized = _normalize_text_statement_items(dict_items)
    note = _clean_line(raw.get("note"))
    empty_reason = _clean_line(raw.get("empty_reason"))
    diagnostic = _clean_line(raw.get("diagnostic"))
    if diagnostic is None:
        if note is not None:
            diagnostic = f"Statements: {note}"
        elif normalized:
            proposed = raw.get("proposed_count")
            verified = raw.get("verified_count")
            dropped = raw.get("dropped_count")
            if isinstance(proposed, int) and isinstance(verified, int):
                if isinstance(dropped, int) and dropped > 0:
                    diagnostic = (
                        f"Statements: model call used; {proposed} proposed, {verified} verified "
                        f"({dropped} dropped: quote not found in text)"
                    )
                else:
                    diagnostic = (
                        f"Statements: model call used; {proposed} proposed, {verified} verified"
                    )
            else:
                diagnostic = f"Statements: {len(normalized)} verified"
        else:
            reason_label = empty_reason or "stub extractor in use"
            diagnostic = f"Statements: none ({reason_label})"
    if not normalized and empty_reason is None:
        empty_reason = "model call failed" if note is not None else "none passed verification"
    return {
        "statements": normalized,
        "note": note,
        "empty_reason": empty_reason,
        "diagnostic": diagnostic,
    }


def load_text_statements(path: Path) -> list[dict[str, str | int | None]]:
    """Load validated text statements from a side JSON file; return [] if absent."""
    loaded = load_text_statements_payload(path)
    return loaded[0] if loaded is not None else []


def inject_text_statements_section(
    rendered: dict[str, str],
    statements: Sequence[Mapping[str, Any]],
    *,
    note: str | None = None,
    empty_reason: str | None = None,
    diagnostic: str | None = None,
    show_when_empty: bool = True,
    templates_dir: Path = TEMPLATES_DIR,
) -> dict[str, str]:
    """Render/replace the 'What the paper claims (stated in text, not checked)' section."""
    normalized = _normalize_text_statement_items(statements)
    clean_note = _clean_line(note)
    clean_reason = _clean_line(empty_reason)
    clean_diagnostic = _clean_line(diagnostic)
    if not normalized and clean_reason is None:
        clean_reason = "model call failed" if clean_note else "stub extractor in use"
    if clean_diagnostic is None:
        if clean_note:
            clean_diagnostic = f"Statements: {clean_note}"
        elif normalized:
            clean_diagnostic = f"Statements: {len(normalized)} verified"
        else:
            clean_diagnostic = f"Statements: none ({clean_reason})"

    if not normalized and not show_when_empty:
        return rendered

    updated = dict(rendered)
    md_env = Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    html_env = Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )

    if "report.md" in updated:
        section_md = md_env.get_template("text_statements.md.j2").render(
            statements=normalized,
            empty_reason=clean_reason,
            diagnostic=clean_diagnostic,
        )
        base_md = updated["report.md"]
        idx_md = base_md.find(_TEXT_STATEMENTS_MD_HEADING)
        if idx_md != -1:
            next_heading = base_md.find("\n## ", idx_md + len(_TEXT_STATEMENTS_MD_HEADING))
            tail = base_md[next_heading:].lstrip("\n") if next_heading != -1 else ""
            before = base_md[:idx_md].rstrip()
            if tail:
                updated["report.md"] = f"{before}\n\n{section_md.strip()}\n\n{tail.rstrip()}\n"
            else:
                updated["report.md"] = f"{before}\n\n{section_md.strip()}\n"
        else:
            updated["report.md"] = base_md.rstrip() + "\n\n" + section_md.strip() + "\n"

    if "report.html" in updated:
        section_html = html_env.get_template("text_statements.html.j2").render(
            statements=normalized,
            empty_reason=clean_reason,
            diagnostic=clean_diagnostic,
        )
        doc = updated["report.html"]
        if _TEXT_STATEMENTS_HTML_RE.search(doc):
            updated["report.html"] = _TEXT_STATEMENTS_HTML_RE.sub(
                lambda _m: section_html.strip() + "\n",
                doc,
                count=1,
            )
        else:
            closing = "</body>"
            idx = doc.rfind(closing)
            if idx != -1:
                updated["report.html"] = f"{doc[:idx]}{section_html.strip()}\n{doc[idx:]}"
            else:
                updated["report.html"] = f"{doc}\n{section_html.strip()}\n"

    return updated


def inject_text_statements_from_file(
    rendered: dict[str, str],
    path: Path,
    *,
    templates_dir: Path = TEMPLATES_DIR,
) -> dict[str, str]:
    """Read ``text_statements.json`` and replace/inject the section (always present)."""
    meta = load_text_statements_metadata(path)
    if meta is None:
        return inject_text_statements_section(
            rendered,
            [],
            empty_reason="stub extractor in use",
            diagnostic="Statements: none (stub extractor in use)",
            show_when_empty=True,
            templates_dir=templates_dir,
        )
    return inject_text_statements_section(
        rendered,
        meta["statements"],
        note=meta["note"],
        empty_reason=meta["empty_reason"],
        diagnostic=meta["diagnostic"],
        show_when_empty=True,
        templates_dir=templates_dir,
    )
