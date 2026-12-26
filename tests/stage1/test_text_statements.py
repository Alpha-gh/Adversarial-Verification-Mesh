"""Offline tests for the deterministic paper text statement scanner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mesh.contracts import ReasonCode
from mesh.extractor import (
    MAX_TEXT_STATEMENT_CHARS,
    MAX_TEXT_STATEMENTS,
    TEXT_STATEMENTS_FILENAME,
    ArxivClaimExtractor,
    TextStatement,
    load_text_statements,
    scan_pages_for_text_statements,
    scan_text_for_text_statements,
    write_text_statements,
)
from mesh.ingest.models import FetchedPaper, PaperMetadata, RepoReconResult
from mesh.ingest.pdf_guard import InspectedPdf
from mesh.llm.models import LLMRequest, LLMResponse, UsageSummary


def test_matches_number_and_metric_words_and_skips_non_matches() -> None:
    pages = [
        (
            "Introduction without numbers. "
            "Our method improves accuracy to 81.4% on Cora. "
            "We ran 5 epochs total. "
            "Accuracy is important for evaluation. "
            "As shown in Fig. 2, our model achieves F1 of 0.91."
        ),
        (
            "The detector attains precision of 92% and recall of 88%. "
            "It cuts error down to 3.5% with AUC 0.97 and 4x speedup. "
            "Our baseline outperforms prior work by 2 points and reduces memory by 30%."
        ),
    ]
    statements = scan_pages_for_text_statements(pages)
    texts = [s.text for s in statements]

    assert any("improves accuracy to 81.4%" in t for t in texts)
    assert any("Fig. 2, our model achieves F1 of 0.91." in t for t in texts)
    assert any("precision of 92% and recall of 88%." in t for t in texts)
    assert any("error down to 3.5% with AUC 0.97 and 4x speedup." in t for t in texts)
    assert any("outperforms prior work by 2 points and reduces memory by 30%." in t for t in texts)
    assert not any("5 epochs total" in t for t in texts)
    assert not any("Accuracy is important" in t for t in texts)
    assert statements[0].page == 1
    assert statements[-1].page == 2


def test_strips_control_chars_truncates_at_300_caps_at_15_and_deduplicates() -> None:
    long_sentence = "Our model improves\x00\x07\taccuracy to 99.1% " + ("word " * 100) + "end."
    repeated = "We reach F1 of 80.5% on test data."
    many_pages = [
        f"{repeated} " + " ".join(f"Trial {i} achieves recall of {70 + i}%." for i in range(1, 20))
    ]
    many_pages.append(f"{repeated} {long_sentence}")

    # Check truncation & control-char removal on the long sentence directly.
    single = scan_text_for_text_statements(long_sentence, page=4)
    assert len(single) == 1
    assert single[0].page == 4
    assert len(single[0].text) == MAX_TEXT_STATEMENT_CHARS
    assert "\x00" not in single[0].text
    assert "\x07" not in single[0].text
    assert "\t" not in single[0].text
    assert "improves accuracy to 99.1%" in single[0].text

    # Check 15-item cap and deduplication across pages.
    capped = scan_pages_for_text_statements(many_pages)
    assert len(capped) == MAX_TEXT_STATEMENTS
    assert len({s.text for s in capped}) == MAX_TEXT_STATEMENTS
    assert capped[0].text == repeated
    assert capped[0].page == 1


def test_write_and_load_text_statements_side_file(tmp_path: Path) -> None:
    path = tmp_path / "runs" / "job-1" / TEXT_STATEMENTS_FILENAME
    assert load_text_statements(path) == []

    items = [
        TextStatement(text="Our method improves accuracy to 85%.", page=2),
        TextStatement(text="F1 reaches 0.77 <script>alert(1)</script>.", page=None),
    ]
    write_text_statements(path, items)
    loaded = load_text_statements(path)
    assert loaded == items

    bad_path = tmp_path / "bad.json"
    bad_path.write_text("{not json", encoding="utf-8")
    assert load_text_statements(bad_path) == []


def test_extractor_populates_last_text_statements_without_creating_claims(tmp_path: Path) -> None:
    class _NoCallLLM:
        def __init__(self) -> None:
            self.table_calls = 0

        @property
        def model(self) -> str:
            return "offline"

        def generate_json(self, request: LLMRequest) -> LLMResponse:
            if request.prompt_name != "claim_statements":
                self.table_calls += 1
                raise AssertionError("Table-claim LLM must not be called for NO_REPO paper")
            raise RuntimeError("language model unavailable")

        def usage_summary(self) -> UsageSummary:
            return UsageSummary(
                model="offline",
                prompt_hash="",
                tokens=0,
                cost=0.0,
                prompt_tokens=0,
                completion_tokens=0,
                live_calls=0,
                cached_calls=0,
                replayed_calls=0,
            )

    class _NoRepoRecon:
        def recon_from_paper_text(self, **_kwargs: Any) -> RepoReconResult:
            return RepoReconResult(
                status="NO_REPO",
                reason_code=ReasonCode.NO_REPO,
                detail="No public repository link found.",
            )

    class _LatexFetcher:
        def fetch(self, _raw: str) -> FetchedPaper:
            return FetchedPaper(
                metadata=PaperMetadata(
                    arxiv_id="2401.09999",
                    base_id="2401.09999",
                    version=1,
                    title="Text Statements Paper",
                    authors=("A. Author",),
                    summary="Our approach improves accuracy by 12%.",
                ),
                source_kind="latex",
                tex_files={
                    "main.tex": (
                        "\\begin{abstract}Our approach improves accuracy by 12%.\\end{abstract}"
                        " We observe F1 of 0.88 on benchmark A."
                    )
                },
                pdf_path=None,
                cache_dir=tmp_path,
                from_cache=True,
            )

    extractor = ArxivClaimExtractor(
        fetcher=_LatexFetcher(),
        recon_client=_NoRepoRecon(),
        llm_client=_NoCallLLM(),
        pdf_inspector=lambda _p, **_kw: InspectedPdf(
            sha256="c" * 64,
            size_bytes=128,
            page_count=1,
            title="PDF Text Paper",
            filename="paper.pdf",
            first_page_text="Our PDF model reduces error to 4.2%.",
            full_text="Our PDF model reduces error to 4.2%.",
            tables=(),
        ),
    )

    arxiv_res = extractor.extract("https://arxiv.org/abs/2401.09999")
    assert arxiv_res.claims == []
    assert all(item.reason_code == ReasonCode.NO_REPO for item in arxiv_res.skipped)
    assert any("improves accuracy by 12%" in s.text for s in extractor.last_text_statements)
    assert any("F1 of 0.88" in s.text for s in extractor.last_text_statements)

    dummy_pdf = tmp_path / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n")
    pdf_res = extractor.extract_pdf(dummy_pdf)
    assert pdf_res.claims == []
    assert any("reduces error to 4.2%" in s.text for s in extractor.last_text_statements)
