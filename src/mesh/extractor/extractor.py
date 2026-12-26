"""Stage 1 ArxivClaimExtractor implementing ClaimExtractor (v1.0) and PdfClaimExtractor (v1.1)."""

from __future__ import annotations

import importlib
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from mesh.contracts.enums import PaperSourceKind, ReasonCode, ToleranceMode
from mesh.contracts.models import (
    Claim,
    ClaimsFile,
    EntrySpec,
    ExtractionTrace,
    PaperInfo,
    Provenance,
    RepoRef,
    SchemaVersion,
    SkippedItem,
    Tolerance,
)
from mesh.extractor.claim_statements import (
    ClaimStatementsResult,
    extract_claim_statements_with_llm,
    read_pdf_pages_text,
)
from mesh.extractor.schema import (
    LLM_PROPOSAL_SCHEMA,
    ContextLimits,
    build_claim_extraction_prompt,
)
from mesh.extractor.text_statements import TextStatement
from mesh.extractor.validators import (
    DroppedClaimRecord,
    adjust_confidence_for_mentions,
    build_claim_id,
    build_pdf_claim_id,
    clamp_timeout,
    dedupe_and_select_top,
    detect_needs,
    detect_private_data_hint,
    reconcile_argv_with_readme,
    resolve_seed_and_determinism,
    validate_and_refine_output_pattern,
    validate_argv_allowlist,
    validate_grounding,
    validate_output_spec,
)
from mesh.ingest.github_guard import parse_github_repo_url
from mesh.ingest.guard import parse_arxiv_input
from mesh.ingest.latex_parser import parse_latex_tables
from mesh.ingest.models import FetchedPaper, PaperMetadata, ParsedTable, RepoReconResult
from mesh.ingest.pdf_guard import InspectedPdf, PdfGuardSettings, inspect_pdf
from mesh.ingest.pdf_parser import parse_pdf_tables
from mesh.llm.errors import InvalidLLMOutputError, SchemaValidationError
from mesh.llm.models import LLMClient, LLMRequest, LLMResponse
from mesh.llm.prompts import load_prompt

logger = logging.getLogger(__name__)

_MAX_NO_REPO_TABLE_SKIPPED = 20
_MAX_SKIPPED_HINT_CHARS = 300
_MAX_NO_REPO_CAPTION_CHARS = 60
_MAX_NO_REPO_SAMPLE_CELLS = 3
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_PAGE_TABLE_CAPTION_RE = re.compile(r"^\s*(Table\s*\d+(?:[:.\s].*)?)$", re.IGNORECASE)
_TABLE_PREFIX_RE = re.compile(r"^\s*Table\s+(\d+)\b\s*(?:([:.])\s*(.*))?$", re.IGNORECASE)
_TABLE_NUMBER_ONLY_RE = re.compile(r"^\s*Table\s+(\d+)\b", re.IGNORECASE)
_REPEATED_TABLE_PREFIX_RE = re.compile(r"^(?:Table\s+\d+\s*[:.\-\u2013\u2014]?\s*)+", re.IGNORECASE)
_SENTENCE_CONTINUATION_RE = re.compile(
    r"\b(?:The\s+results\s+show|We\s+(?:compare|report|evaluate|present|observe|list)|"
    r"This\s+table\s+(?:shows|lists|reports|compares|presents)|"
    r"Note\s+that|Values\s+are|All\s+numbers|Each\s+row|Results\s+(?:are|show))\b",
    re.IGNORECASE,
)
_UNREADABLE_PAGE_RE = re.compile(r"^link annotations unreadable on page\s+(\d+)$", re.IGNORECASE)


def _truncate_at_word_boundary(text: str, max_chars: int) -> str:
    """Truncate text to at most max_chars without splitting a word when possible."""
    if len(text) <= max_chars:
        return text
    limit = max_chars - 3
    if limit <= 0:
        return text[:max_chars]
    chunk = text[:limit]
    cut = chunk.rsplit(" ", 1)[0] if " " in chunk and not text[limit].isspace() else chunk
    cut = cut.rstrip(" .:-\u2013\u2014;,")
    if not cut:
        cut = chunk.rstrip()
    return f"{cut}..."


def _format_table_label(raw_caption: str, fallback_label: str) -> str:
    """Format a table label as ``Table <n>`` plus at most 60 chars of clean caption.

    Caption text is accepted only when ``Table <n>`` starts the line and is immediately
    followed by ``.`` or ``:``. Otherwise returns ``Table <n>`` (or ``fallback_label``
    when the line does not start with ``Table <n>``).
    """
    cleaned = _clean_hint_fragment(raw_caption)
    if not cleaned:
        return fallback_label

    match = _TABLE_PREFIX_RE.match(cleaned)
    if match is None:
        num_match = _TABLE_NUMBER_ONLY_RE.match(cleaned)
        if num_match is not None:
            return f"Table {num_match.group(1)}"
        return fallback_label

    table_num = match.group(1)
    prefix = f"Table {table_num}"
    punctuation = match.group(2)
    raw_rest = match.group(3) or ""
    if punctuation not in (".", ":"):
        return prefix

    rest = _REPEATED_TABLE_PREFIX_RE.sub("", raw_rest).strip(" .:-\u2013\u2014")
    if not rest:
        return prefix

    # Cut at the first sentence-like continuation phrase.
    cont = _SENTENCE_CONTINUATION_RE.search(rest)
    if cont is not None:
        rest = rest[: cont.start()].strip(" .:-\u2013\u2014;,")

    # Cut at the first period (preserving decimals like "p=0.05" or "v1.2").
    period_match = re.search(r"\.(?:\s|$)", rest)
    if period_match is not None:
        rest = rest[: period_match.start()].strip(" .:-\u2013\u2014;,")

    if not rest:
        return prefix

    if len(rest) > _MAX_NO_REPO_CAPTION_CHARS:
        rest = _truncate_at_word_boundary(rest, _MAX_NO_REPO_CAPTION_CHARS)
    return f"{prefix}: {rest}"


def _collapse_annotation_notes(trace_notes: Sequence[str]) -> list[str]:
    """Collapse per-page unreadable-annotation notes into one summary note for hints."""
    unreadable_pages: set[int] = set()
    other_notes: list[str] = []
    for note in trace_notes:
        cleaned = _clean_hint_fragment(note)
        if not cleaned:
            continue
        match = _UNREADABLE_PAGE_RE.match(cleaned)
        if match is not None:
            unreadable_pages.add(int(match.group(1)))
        else:
            other_notes.append(cleaned)
    if unreadable_pages:
        other_notes.insert(0, f"link annotations unreadable on {len(unreadable_pages)} page(s)")
    return other_notes


def _clean_hint_fragment(raw: str) -> str:
    cleaned = _CTRL_CHARS_RE.sub(" ", raw)
    return " ".join(cleaned.split())


def _truncate_skipped_hint(text: str, *, max_chars: int = _MAX_SKIPPED_HINT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3].rstrip() + "..."


def _extract_uri_from_annot(entry: Any) -> str | None:
    if not isinstance(entry, dict):
        return None
    raw_uri: Any = entry.get("uri") or entry.get("URI")
    if raw_uri is None:
        data = entry.get("data")
        if isinstance(data, dict):
            raw_uri = data.get("uri") or data.get("URI")
    if raw_uri is None:
        action = entry.get("A")
        if isinstance(action, dict):
            raw_uri = action.get("URI") or action.get("uri")
    if isinstance(raw_uri, bytes):
        raw_uri = raw_uri.decode("latin-1", errors="ignore")
    if isinstance(raw_uri, str):
        cleaned = _clean_hint_fragment(raw_uri)
        return cleaned or None
    return None


def _scan_pdf_links_and_captions(
    pdf_path: Path,
    *,
    read_links: bool,
    caption_pages: set[int],
) -> tuple[list[str], dict[int, list[str]], list[str]]:
    """Safely read link annotations/hyperlinks and table captions per page.

    Any per-page failure reading ``page.annots`` or ``page.hyperlinks`` (such as
    ``MalformedPDFException`` or ``RecursionError``) is caught per page, recorded as
    a trace note ``"link annotations unreadable on page N"``, and never aborts
    text-based repository discovery.
    """
    urls: list[str] = []
    seen_urls: set[str] = set()
    captions_by_page: dict[int, list[str]] = {}
    trace_notes: list[str] = []

    if not read_links and not caption_pages:
        return urls, captions_by_page, trace_notes

    try:
        pdfplumber = importlib.import_module("pdfplumber")
    except ImportError:
        return urls, captions_by_page, trace_notes

    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            for page_idx, page in enumerate(pdf.pages, start=1):
                if read_links:
                    page_failed = False
                    for attr_name in ("annots", "hyperlinks"):
                        try:
                            entries = getattr(page, attr_name, None) or []
                            for entry in entries:
                                uri = _extract_uri_from_annot(entry)
                                if uri and uri not in seen_urls:
                                    seen_urls.add(uri)
                                    urls.append(uri)
                        except Exception as exc:
                            page_failed = True
                            logger.debug(
                                "Could not read %s on page %d (%s).",
                                attr_name,
                                page_idx,
                                type(exc).__name__,
                            )
                    if page_failed:
                        trace_notes.append(f"link annotations unreadable on page {page_idx}")

                if page_idx in caption_pages:
                    try:
                        text = page.extract_text() or ""
                    except Exception:
                        text = ""
                    found = [
                        _clean_hint_fragment(line)
                        for line in text.splitlines()
                        if _PAGE_TABLE_CAPTION_RE.match(line) is not None
                    ]
                    if found:
                        captions_by_page[page_idx] = found
            if trace_notes:
                count = len(trace_notes)
                noun = "page" if count == 1 else "pages"
                logger.warning("link annotations unreadable on %d %s", count, noun)
    except Exception as exc:
        logger.warning("Could not open PDF for link/caption scan (%s).", type(exc).__name__)
        if read_links and not trace_notes:
            trace_notes.append("link annotations unreadable on page 1")

    return urls, captions_by_page, trace_notes


def _build_no_repo_skipped_items(
    tables: Sequence[ParsedTable],
    repo_detail: str | None,
    *,
    page_captions: dict[int, list[str]] | None = None,
    trace_notes: Sequence[str] = (),
) -> list[SkippedItem]:
    """Build bounded NO_REPO SkippedItem entries describing parsed tables without LLM calls."""
    repo_hint = _clean_hint_fragment(
        repo_detail or "No public GitHub repository link found in PDF."
    )
    collapsed_notes = _collapse_annotation_notes(trace_notes)
    if collapsed_notes:
        notes_text = "; ".join(collapsed_notes)
        repo_hint = f"{repo_hint} ({notes_text})"
    items: list[SkippedItem] = [
        SkippedItem(
            hint=_truncate_skipped_hint(repo_hint),
            reason_code=ReasonCode.NO_REPO,
        )
    ]

    if not tables:
        items.append(
            SkippedItem(
                hint="No parseable tables found in paper.",
                reason_code=ReasonCode.NO_REPO,
            )
        )
        return items

    numeric_entries: list[tuple[str, str, int, list[str]]] = []
    zero_numeric_count = 0
    caption_cursor: dict[int, int] = {}

    for idx, table in enumerate(tables, start=1):
        page_num = table.page
        col_headers = table.column_headers[-1] if table.column_headers else []

        numeric_count = 0
        samples: list[str] = []
        for row_idx, row in enumerate(table.rows):
            if row_idx < table.header_row_count:
                continue
            row_label_raw = row[0].text if row else ""
            row_label = _clean_hint_fragment(row_label_raw) or f"row {row_idx}"
            for col_idx, cell in enumerate(row):
                if cell.is_header or cell.value is None:
                    continue
                numeric_count += 1
                if len(samples) < _MAX_NO_REPO_SAMPLE_CELLS:
                    col_raw = col_headers[col_idx] if col_idx < len(col_headers) else ""
                    col_label = (
                        _clean_hint_fragment(col_raw) or f"column {col_idx} (header not parsed)"
                    )
                    val_label = _clean_hint_fragment(cell.text) or str(cell.value)
                    samples.append(f"{row_label} | {col_label}: {val_label}")

        if numeric_count == 0:
            zero_numeric_count += 1
            continue

        raw_caption = _clean_hint_fragment(table.caption or "")
        if not raw_caption and page_captions and page_num is not None:
            candidates = page_captions.get(page_num) or []
            if candidates:
                cursor = caption_cursor.get(page_num, 0)
                raw_caption = candidates[cursor] if cursor < len(candidates) else candidates[0]
                caption_cursor[page_num] = cursor + 1

        fallback_label = _clean_hint_fragment(table.label or "") or f"Table {idx}"
        if raw_caption:
            heading = _format_table_label(raw_caption, fallback_label)
        else:
            heading = fallback_label
        page_text = f"page {page_num}" if page_num is not None else "page ?"
        numeric_entries.append((heading, page_text, numeric_count, samples))

    for heading, page_text, numeric_count, samples in numeric_entries[:_MAX_NO_REPO_TABLE_SKIPPED]:
        base = (
            f"{heading} ({page_text}): {numeric_count} numeric cells; not checked, no public repo."
        )
        hint = f"{base} e.g. {'; '.join(samples)}" if samples else base
        items.append(
            SkippedItem(
                hint=_truncate_skipped_hint(hint),
                reason_code=ReasonCode.NO_REPO,
            )
        )

    omitted = len(numeric_entries) - _MAX_NO_REPO_TABLE_SKIPPED
    if omitted > 0:
        items.append(
            SkippedItem(
                hint=(
                    f"{omitted} additional table(s) omitted "
                    f"(showing first {_MAX_NO_REPO_TABLE_SKIPPED})."
                ),
                reason_code=ReasonCode.NO_REPO,
            )
        )
    if zero_numeric_count > 0:
        items.append(
            SkippedItem(
                hint=f"{zero_numeric_count} other table(s) had no numeric cells.",
                reason_code=ReasonCode.NO_REPO,
            )
        )
    return items


_ABSTRACT_RE = re.compile(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", re.DOTALL)
_FOOTNOTE_RE = re.compile(r"\\footnote\{([^{}]*)\}")


class ExtractionError(RuntimeError):
    """Raised when Stage 1 claim extraction fails after bounded schema retries."""


class PaperFetcherProtocol(Protocol):
    """Structural interface matching ``mesh.ingest.ArxivFetcher``."""

    def fetch(self, raw_input: str) -> FetchedPaper: ...


class RepoReconProtocol(Protocol):
    """Structural interface matching ``mesh.ingest.GitHubReconClient``."""

    def recon_from_paper_text(
        self,
        *,
        abstract: str = "",
        footnotes: Sequence[str] = (),
        body: str = "",
        readme: str = "",
        paper_title: str = "",
    ) -> RepoReconResult: ...


PdfInspectFn = Callable[..., InspectedPdf]


@dataclass(frozen=True)
class ExtractorSettings:
    """Configurable knobs for ``ArxivClaimExtractor``."""

    schema_version: Literal["1.0"] = "1.0"
    pdf_schema_version: Literal["1.1"] = "1.1"
    max_claims: int = 3
    default_tolerance_mode: ToleranceMode = ToleranceMode.ABS
    default_tolerance_value: float = 0.005
    min_timeout_s: int = 30
    max_timeout_s: int = 600
    max_schema_retries: int = 2
    latex_confidence: float = 0.9
    pdf_confidence: float = 0.6
    skip_gpu_claims: bool = True
    context_limits: ContextLimits = field(default_factory=ContextLimits)
    pdf_guard: PdfGuardSettings = field(default_factory=PdfGuardSettings)


def _extract_tex_sections(paper: FetchedPaper) -> tuple[str, list[str], str]:
    all_tex = "\n\n".join(paper.tex_files.values())
    abstract_parts = [m.group(1).strip() for m in _ABSTRACT_RE.finditer(all_tex)]
    abstract = "\n".join(abstract_parts) if abstract_parts else paper.metadata.summary
    footnotes = [m.group(1).strip() for m in _FOOTNOTE_RE.finditer(all_tex)]
    return abstract, footnotes, all_tex


def _parse_paper_tables(paper: FetchedPaper) -> list[ParsedTable]:
    if paper.source_kind == "latex":
        tables: list[ParsedTable] = []
        for filename, content in sorted(paper.tex_files.items()):
            tables.extend(parse_latex_tables(content, source_file=filename))
        return tables
    if paper.pdf_path is not None:
        return parse_pdf_tables(paper.pdf_path)
    return []


class ArxivClaimExtractor:
    """Stage 1 extractor supporting both arXiv URLs (v1.0) and uploaded PDFs (v1.1)."""

    def __init__(
        self,
        *,
        fetcher: PaperFetcherProtocol,
        recon_client: RepoReconProtocol,
        llm_client: LLMClient,
        settings: ExtractorSettings | None = None,
        pdf_inspector: PdfInspectFn | None = None,
    ) -> None:
        self._fetcher = fetcher
        self._recon_client = recon_client
        self._llm_client = llm_client
        self._settings = settings or ExtractorSettings()
        self._pdf_inspector: PdfInspectFn = pdf_inspector or inspect_pdf
        self.last_dropped: list[DroppedClaimRecord] = []
        self.last_trace_notes: list[str] = []
        self.last_text_statements: list[TextStatement] = []
        self.last_text_statements_result: ClaimStatementsResult | None = None

    def _trace_from_usage(self) -> ExtractionTrace:
        summary = self._llm_client.usage_summary()
        return ExtractionTrace(
            model=summary.model or self._llm_client.model,
            prompt_hash=summary.prompt_hash,
            tokens=summary.tokens,
            cost=summary.cost,
        )

    def _call_llm_with_retries(
        self,
        *,
        system_instruction: str,
        base_user_prompt: str,
        prompt_name: str,
        prompt_version: str,
        source_hash: str | None = None,
    ) -> LLMResponse:
        max_attempts = max(0, self._settings.max_schema_retries) + 1
        last_error: Exception | None = None

        for attempt in range(max_attempts):
            if attempt == 0:
                user_prompt = base_user_prompt
            else:
                user_prompt = (
                    f"{base_user_prompt}\n\n"
                    f"[SCHEMA_RETRY {attempt}] Previous reply was invalid ({last_error}). "
                    "Return ONLY valid JSON matching the exact schema."
                )
            request = LLMRequest(
                user_prompt=user_prompt,
                response_schema=LLM_PROPOSAL_SCHEMA,
                system_instruction=system_instruction,
                prompt_name=prompt_name,
                prompt_version=prompt_version,
                source_hash=source_hash,
            )
            try:
                return self._llm_client.generate_json(request)
            except (InvalidLLMOutputError, SchemaValidationError) as exc:
                last_error = exc
                logger.warning(
                    "Claim proposal attempt %d/%d failed schema/output validation: %s",
                    attempt + 1,
                    max_attempts,
                    exc,
                )

        msg = (
            f"Failed to obtain schema-valid claim proposals after {max_attempts} attempts: "
            f"{last_error}"
        )
        raise ExtractionError(msg)

    def _run_extraction_pipeline(
        self,
        *,
        schema_version: SchemaVersion,
        paper_info: PaperInfo,
        repo_ref: RepoRef,
        prompt_metadata: PaperMetadata,
        tables: Sequence[ParsedTable],
        recon: RepoReconResult,
        claim_id_fn: Callable[[ParsedTable, int, int, int], str],
        source_hash: str | None = None,
    ) -> ClaimsFile:
        if not tables:
            return ClaimsFile(
                schema_version=schema_version,
                paper=paper_info,
                repo=repo_ref,
                claims=[],
                skipped=[
                    SkippedItem(
                        hint="No parseable tables found in paper.",
                        reason_code=ReasonCode.METRIC_NOT_FOUND,
                    )
                ],
                extraction_trace=self._trace_from_usage(),
            )

        # Build compact prompt (all untrusted paper/table/README text ONLY in user_prompt).
        prompt_template = load_prompt("claim_extraction", "v1")
        user_prompt = build_claim_extraction_prompt(
            metadata=prompt_metadata,
            tables=tables,
            recon=recon,
            max_claims=self._settings.max_claims,
            limits=self._settings.context_limits,
        )

        # Call LLM with bounded schema retries (max 2 retries = 3 total attempts).
        llm_response = self._call_llm_with_retries(
            system_instruction=prompt_template.text,
            base_user_prompt=user_prompt,
            prompt_name=prompt_template.name,
            prompt_version=prompt_template.version,
            source_hash=source_hash,
        )
        raw_proposals = (
            llm_response.data.get("proposals", []) if isinstance(llm_response.data, dict) else []
        )

        # Pure-code deterministic validation and authoritative field assembly.
        valid_claims: list[Claim] = []
        skipped_items: list[SkippedItem] = []
        dropped_records: list[DroppedClaimRecord] = []

        for raw_prop in raw_proposals:
            if not isinstance(raw_prop, dict):
                reason = "proposal is not an object"
                hint = "non-dict proposal"
                dropped_records.append(DroppedClaimRecord(reason=reason, hint=hint))
                skipped_items.append(
                    SkippedItem(hint=f"{hint}: {reason}", reason_code=ReasonCode.METRIC_NOT_FOUND)
                )
                continue

            table_id = str(raw_prop.get("table_id", ""))
            row_idx = raw_prop.get("row") if isinstance(raw_prop.get("row"), int) else None
            col_idx = raw_prop.get("column") if isinstance(raw_prop.get("column"), int) else None
            dataset = str(raw_prop.get("dataset", "")).strip()
            metric = str(raw_prop.get("metric", "")).strip()
            argv_raw: Any = raw_prop.get("argv", [])
            cwd_raw = str(raw_prop.get("cwd", ".")).strip() or "."
            output_raw: Any = raw_prop.get("output", {})
            timeout_raw = int(raw_prop.get("timeout_s", self._settings.max_timeout_s))

            grounded, g_res = validate_grounding(raw_prop, tables, metric)
            if not g_res.ok or grounded is None:
                logger.info(
                    "Dropping ungrounded proposal (table=%s r=%s c=%s)",
                    table_id,
                    row_idx,
                    col_idx,
                )
                reason = f"grounding failed: {g_res.reason}"
                hint = f"{table_id} r={row_idx} c={col_idx}"
                dropped_records.append(
                    DroppedClaimRecord(
                        reason=reason,
                        hint=hint,
                        table_id=table_id,
                        row=row_idx,
                        column=col_idx,
                    )
                )
                skipped_items.append(
                    SkippedItem(hint=f"{hint}: {reason}", reason_code=ReasonCode.METRIC_NOT_FOUND)
                )
                continue

            cell_hint = (
                f"{grounded.paper_ref.table} row={grounded.row} col={grounded.column} "
                f"({grounded.paper_ref.row_label} / {grounded.paper_ref.column_label})"
            )

            argv_res = validate_argv_allowlist(argv_raw, cwd_raw, recon.file_tree)
            if not argv_res.ok:
                logger.info("Dropping proposal with disallowed argv: %s", argv_res.reason)
                reason = f"argv rejected: {argv_res.reason}"
                dropped_records.append(
                    DroppedClaimRecord(
                        reason=reason,
                        hint=cell_hint,
                        table_id=table_id,
                        row=grounded.row,
                        column=grounded.column,
                    )
                )
                skipped_items.append(
                    SkippedItem(
                        hint=f"{cell_hint}: {reason}", reason_code=ReasonCode.METRIC_NOT_FOUND
                    )
                )
                continue

            argv_final = reconcile_argv_with_readme(
                argv_raw,
                dataset=dataset,
                readme=recon.readme,
                cwd=cwd_raw,
                file_tree=recon.file_tree,
            )

            out_spec, out_res = validate_output_spec(output_raw)
            if not out_res.ok or out_spec is None:
                logger.info("Dropping proposal with invalid output spec: %s", out_res.reason)
                reason = f"output spec invalid: {out_res.reason}"
                dropped_records.append(
                    DroppedClaimRecord(
                        reason=reason,
                        hint=cell_hint,
                        table_id=table_id,
                        row=grounded.row,
                        column=grounded.column,
                    )
                )
                skipped_items.append(
                    SkippedItem(
                        hint=f"{cell_hint}: {reason}", reason_code=ReasonCode.METRIC_NOT_FOUND
                    )
                )
                continue

            out_spec, refine_res = validate_and_refine_output_pattern(
                out_spec,
                metric=metric,
                col_label=grounded.paper_ref.column_label,
                table_caption=grounded.table.caption,
                script_contents=recon.script_contents,
                argv=argv_final,
                cwd=cwd_raw,
            )
            if not refine_res.ok or out_spec is None:
                logger.info(
                    "Dropping proposal with ambiguous output pattern: %s", refine_res.reason
                )
                reason = f"output pattern ambiguous: {refine_res.reason}"
                dropped_records.append(
                    DroppedClaimRecord(
                        reason=reason,
                        hint=cell_hint,
                        table_id=table_id,
                        row=grounded.row,
                        column=grounded.column,
                    )
                )
                skipped_items.append(
                    SkippedItem(
                        hint=f"{cell_hint}: {reason}", reason_code=ReasonCode.METRIC_NOT_FOUND
                    )
                )
                continue

            if detect_private_data_hint(recon.readme, argv_final):
                skipped_items.append(
                    SkippedItem(
                        hint=f"{cell_hint}: repository indicates private/restricted dataset.",
                        reason_code=ReasonCode.PRIVATE_DATA,
                    )
                )
                dropped_records.append(
                    DroppedClaimRecord(
                        reason="private/restricted dataset detected",
                        hint=cell_hint,
                        table_id=table_id,
                        row=grounded.row,
                        column=grounded.column,
                    )
                )
                continue

            needs = detect_needs(
                readme=recon.readme,
                argv=argv_final,
                release_assets=recon.release_assets,
            )
            if needs.gpu and self._settings.skip_gpu_claims:
                skipped_items.append(
                    SkippedItem(
                        hint=f"{cell_hint}: requires GPU according to README/argv evidence.",
                        reason_code=ReasonCode.GPU_REQUIRED,
                    )
                )
                dropped_records.append(
                    DroppedClaimRecord(
                        reason="GPU required (skip_gpu_claims=True)",
                        hint=cell_hint,
                        table_id=table_id,
                        row=grounded.row,
                        column=grounded.column,
                    )
                )
                continue

            seed, deterministic = resolve_seed_and_determinism(argv_final, recon.readme)
            timeout_s = clamp_timeout(
                timeout_raw,
                min_timeout_s=self._settings.min_timeout_s,
                max_timeout_s=self._settings.max_timeout_s,
            )

            base_conf = (
                self._settings.pdf_confidence
                if grounded.cell.provenance.source_kind == "pdf"
                else self._settings.latex_confidence
            )
            confidence = adjust_confidence_for_mentions(
                base_conf,
                dataset=dataset,
                metric=metric,
                table=grounded.table,
                readme=recon.readme,
            )

            claim_id = claim_id_fn(
                grounded.table,
                grounded.table_index,
                grounded.row,
                grounded.column,
            )
            claim = Claim(
                schema_version=schema_version,
                claim_id=claim_id,
                paper_ref=grounded.paper_ref,
                dataset=dataset,
                metric=metric,
                reported=grounded.reported,
                reported_resolution=grounded.reported_resolution,
                tolerance=Tolerance(
                    mode=self._settings.default_tolerance_mode,
                    value=self._settings.default_tolerance_value,
                ),
                entry=EntrySpec(
                    argv=list(argv_final),
                    cwd=cwd_raw,
                    timeout_s=timeout_s,
                    seed=seed,
                    deterministic=deterministic,
                    output=out_spec,
                ),
                needs=needs,
                provenance=Provenance(
                    model=llm_response.model,
                    prompt_hash=llm_response.prompt_hash,
                    confidence=confidence,
                ),
            )
            valid_claims.append(claim)

        kept_claims, dedupe_dropped = dedupe_and_select_top(
            valid_claims,
            max_claims=self._settings.max_claims,
        )
        for rec in dedupe_dropped:
            if rec.reason.startswith("duplicate claim cell"):
                continue
            if rec.reason.startswith("exceeded max_claims limit"):
                skipped_items.append(
                    SkippedItem(
                        hint=f"Not selected (claim limit): {rec.hint} ({rec.reason})",
                        reason_code=ReasonCode.METRIC_NOT_FOUND,
                    )
                )
            else:
                skipped_items.append(
                    SkippedItem(
                        hint=f"{rec.hint}: {rec.reason}",
                        reason_code=ReasonCode.METRIC_NOT_FOUND,
                    )
                )
        dropped_records.extend(dedupe_dropped)
        self.last_dropped = dropped_records

        return ClaimsFile(
            schema_version=schema_version,
            paper=paper_info,
            repo=repo_ref,
            claims=kept_claims,
            skipped=skipped_items,
            extraction_trace=self._trace_from_usage(),
        )

    def _run_claim_statements(
        self,
        pages: Sequence[str],
        *,
        pdf_path: Path | None,
        fallback_title: str,
        source_hash: str | None,
    ) -> ClaimStatementsResult:
        result = extract_claim_statements_with_llm(
            pages,
            llm_client=self._llm_client,
            pdf_path=pdf_path,
            fallback_title=fallback_title,
            source_hash=source_hash,
        )
        self.last_text_statements_result = result
        self.last_text_statements = list(result.statements)
        return result

    def extract(self, arxiv_url: str) -> ClaimsFile:
        """Extract validated reproducibility claims from a public arXiv URL or ID (v1.0)."""
        self.last_dropped = []
        self.last_text_statements = []
        self.last_text_statements_result = None

        # 1. Input guard BEFORE any fetch, recon, or LLM call.
        parsed_input = parse_arxiv_input(arxiv_url)

        # 2. Fetch arXiv paper (LaTeX preferred, PDF fallback).
        paper = self._fetcher.fetch(parsed_input.abs_url)
        paper_info = PaperInfo(
            arxiv_id=paper.metadata.arxiv_id,
            title=paper.metadata.title or paper.metadata.arxiv_id,
        )

        # 3. Extract tables and link-discovery text.
        tables = _parse_paper_tables(paper)
        if paper.source_kind == "latex":
            abstract, footnotes, body = _extract_tex_sections(paper)
            stmt_pages = [f"{abstract}\n{body}"] if (abstract or body) else []
            stmt_pdf_path: Path | None = None
        else:
            abstract, footnotes, body = paper.metadata.summary, [], ""
            if paper.pdf_path is not None:
                stmt_pages = read_pdf_pages_text(paper.pdf_path, fallback_full_text=abstract)
                stmt_pdf_path = paper.pdf_path
            else:
                stmt_pages = [abstract] if abstract else []
                stmt_pdf_path = None

        # 4. GitHub reconnaissance (NO_REPO skips table-claim LLM calls).
        recon = self._recon_client.recon_from_paper_text(
            abstract=abstract,
            footnotes=footnotes,
            body=body,
            paper_title=paper_info.title,
        )
        if recon.status == "NO_REPO" or recon.repo is None or recon.commit_sha is None:
            stmt_res = self._run_claim_statements(
                stmt_pages,
                pdf_path=stmt_pdf_path,
                fallback_title=paper_info.title,
                source_hash=None,
            )
            paper_info = paper_info.model_copy(update={"title": stmt_res.title})
            return ClaimsFile(
                schema_version=self._settings.schema_version,
                paper=paper_info,
                repo=None,
                claims=[],
                skipped=[
                    SkippedItem(
                        hint=recon.detail or "No public GitHub repository link found in paper.",
                        reason_code=ReasonCode.NO_REPO,
                    )
                ],
                extraction_trace=self._trace_from_usage(),
            )

        claims_file = self._run_extraction_pipeline(
            schema_version=self._settings.schema_version,
            paper_info=paper_info,
            repo_ref=RepoRef(url=recon.repo.canonical_url, commit=recon.commit_sha),
            prompt_metadata=paper.metadata,
            tables=tables,
            recon=recon,
            claim_id_fn=lambda tbl, idx, r, c: build_claim_id(
                paper.metadata.arxiv_id, tbl, idx, r, c
            ),
            source_hash=None,
        )
        stmt_res = self._run_claim_statements(
            stmt_pages,
            pdf_path=stmt_pdf_path,
            fallback_title=paper_info.title,
            source_hash=None,
        )
        return claims_file.model_copy(
            update={
                "paper": claims_file.paper.model_copy(update={"title": stmt_res.title}),
                "extraction_trace": self._trace_from_usage(),
            }
        )

    def extract_pdf(
        self,
        pdf_path: Path,
        *,
        repo_url: str | None = None,
        source_sha256: str | None = None,
    ) -> ClaimsFile:
        """Extract validated v1.1 claims from an uploaded PDF (``PdfClaimExtractor``)."""
        self.last_dropped = []
        self.last_trace_notes = []
        self.last_text_statements = []
        self.last_text_statements_result = None

        # 1. Validate explicit repo_url immediately (before parsing or any LLM call).
        validated_repo_url: str | None = None
        if repo_url is not None:
            validated_repo_url = parse_github_repo_url(repo_url).canonical_url

        # 2. PDF guard, SHA-256 verification, and isolated child-process parsing.
        #    Never executes anything from the PDF and never logs paper text.
        inspected = self._pdf_inspector(
            Path(pdf_path),
            source_sha256=source_sha256,
            settings=self._settings.pdf_guard,
            extract_tables=True,
        )
        stmt_pages = read_pdf_pages_text(Path(pdf_path), fallback_full_text=inspected.full_text)

        caption_pages = {
            tbl.page
            for tbl in inspected.tables
            if tbl.page is not None and not _clean_hint_fragment(tbl.caption or "")
        }
        annotation_urls, page_captions, trace_notes = _scan_pdf_links_and_captions(
            Path(pdf_path),
            read_links=validated_repo_url is None,
            caption_pages=caption_pages,
        )
        self.last_trace_notes = trace_notes

        paper_info = PaperInfo(
            arxiv_id=None,
            title=inspected.title,
            source_kind=PaperSourceKind.PDF_UPLOAD,
            source_sha256=inspected.sha256,
            doi=None,
        )

        # 3. GitHub recon: explicit validated URL or link discovery from PDF text + annotations.
        if validated_repo_url is not None:
            recon_repo_fn = getattr(self._recon_client, "recon_repo", None)
            if callable(recon_repo_fn):
                recon = recon_repo_fn(validated_repo_url)
            else:
                recon = self._recon_client.recon_from_paper_text(
                    abstract=validated_repo_url,
                    paper_title=inspected.title,
                )
        else:
            recon = self._recon_client.recon_from_paper_text(
                abstract=inspected.first_page_text,
                footnotes=annotation_urls,
                body=inspected.full_text,
                paper_title=inspected.title,
            )

        if recon.status == "NO_REPO" or recon.repo is None or recon.commit_sha is None:
            stmt_res = self._run_claim_statements(
                stmt_pages,
                pdf_path=Path(pdf_path),
                fallback_title=inspected.title,
                source_hash=inspected.sha256,
            )
            paper_info = paper_info.model_copy(update={"title": stmt_res.title})
            return ClaimsFile(
                schema_version=self._settings.pdf_schema_version,
                paper=paper_info,
                repo=None,
                claims=[],
                skipped=_build_no_repo_skipped_items(
                    inspected.tables,
                    recon.detail,
                    page_captions=page_captions,
                    trace_notes=trace_notes,
                ),
                extraction_trace=self._trace_from_usage(),
            )

        pdf_id_prefix = f"pdf:{inspected.sha256[:12]}"
        prompt_metadata = PaperMetadata(
            arxiv_id=pdf_id_prefix,
            base_id=pdf_id_prefix,
            version=None,
            title=inspected.title,
            authors=(),
            summary=inspected.first_page_text,
        )

        claims_file = self._run_extraction_pipeline(
            schema_version=self._settings.pdf_schema_version,
            paper_info=paper_info,
            repo_ref=RepoRef(url=recon.repo.canonical_url, commit=recon.commit_sha),
            prompt_metadata=prompt_metadata,
            tables=inspected.tables,
            recon=recon,
            claim_id_fn=lambda tbl, idx, r, c: build_pdf_claim_id(inspected.sha256, tbl, idx, r, c),
            source_hash=inspected.sha256,
        )
        stmt_res = self._run_claim_statements(
            stmt_pages,
            pdf_path=Path(pdf_path),
            fallback_title=inspected.title,
            source_hash=inspected.sha256,
        )
        return claims_file.model_copy(
            update={
                "paper": claims_file.paper.model_copy(update={"title": stmt_res.title}),
                "extraction_trace": self._trace_from_usage(),
            }
        )
