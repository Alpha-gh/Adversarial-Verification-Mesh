"""Offline tests for unlabeled output pattern rejection and print-statement tightening."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from mesh.contracts import OutputKind, OutputSpec, ReasonCode
from mesh.extractor.extractor import ArxivClaimExtractor, ExtractorSettings
from mesh.extractor.validators import (
    pattern_has_text_label,
    validate_and_refine_output_pattern,
)
from mesh.ingest.models import (
    CellProvenance,
    FetchedPaper,
    PaperMetadata,
    ParsedGitHubRepo,
    ParsedTable,
    RepoReconResult,
    ScriptFile,
    TableCell,
)
from mesh.llm.models import LLMRequest, LLMResponse, LLMUsage, UsageSummary


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        (r"([0-9.]+)", False),
        (r"^\s*([0-9.]+)\s*$", False),
        (r"(?i)([0-9.]+)", False),
        (r"(?:[:=]\s*)?([0-9.]+)", False),
        (r"([0-9.]+)%", False),
        (r"(?:Accuracy:)?\s*([0-9.]+)", False),
        (r"(?:Accuracy:|)\s*([0-9.]+)", False),
        (r"Accuracy:\s*([0-9.]+)", True),
        (r"Test Accuracy:\s*([0-9.]+)", True),
        (r"F1:\s*([0-9.]+)", True),
        (r"(?:Test|Val)\s+Acc:\s*([0-9.]+)", True),
    ],
)
def test_pattern_has_text_label(pattern: str, expected: bool) -> None:
    assert pattern_has_text_label(pattern) is expected


def _make_table(*, caption: str) -> ParsedTable:
    headers = [
        TableCell(
            value=None,
            std=None,
            is_percent=False,
            is_bold=False,
            reported_resolution=None,
            text="Model",
            provenance=CellProvenance(
                table_label="tab:res",
                row=0,
                column=0,
                raw_text="Model",
                source_kind="latex",
                page=None,
            ),
            is_header=True,
            confidence=1.0,
        ),
        TableCell(
            value=None,
            std=None,
            is_percent=False,
            is_bold=False,
            reported_resolution=None,
            text="DatasetA",
            provenance=CellProvenance(
                table_label="tab:res",
                row=0,
                column=1,
                raw_text="DatasetA",
                source_kind="latex",
                page=None,
            ),
            is_header=True,
            confidence=1.0,
        ),
    ]
    data_row = [
        TableCell(
            value=None,
            std=None,
            is_percent=False,
            is_bold=False,
            reported_resolution=None,
            text="ModelX",
            provenance=CellProvenance(
                table_label="tab:res",
                row=1,
                column=0,
                raw_text="ModelX",
                source_kind="latex",
                page=None,
            ),
            is_header=False,
            confidence=1.0,
        ),
        TableCell(
            value=81.0,
            std=None,
            is_percent=False,
            is_bold=False,
            reported_resolution=0.1,
            text="81.0",
            provenance=CellProvenance(
                table_label="tab:res",
                row=1,
                column=1,
                raw_text="81.0",
                source_kind="latex",
                page=None,
            ),
            is_header=False,
            confidence=1.0,
        ),
    ]
    return ParsedTable(
        table_id="tab:res",
        label="tab:res",
        caption=caption,
        column_headers=[["Model", "DatasetA"]],
        row_headers=["ModelX"],
        rows=[headers, data_row],
        source_kind="latex",
        confidence=1.0,
        page=None,
        source_file="paper.tex",
        header_row_count=1,
    )


class _FakeFetcher:
    def fetch(self, _url: str) -> FetchedPaper:
        return FetchedPaper(
            source_kind="latex",
            metadata=PaperMetadata(
                arxiv_id="2401.12345v1",
                base_id="2401.12345",
                version="v1",
                title="Synthetic Evaluation",
                authors=("Author",),
                summary="https://github.com/example-org/eval-repo",
            ),
            tex_files={"paper.tex": ""},
            pdf_path=None,
            cache_dir=Path("."),
            from_cache=False,
        )


class _FakeRecon:
    def __init__(self, script_contents: tuple[ScriptFile, ...]) -> None:
        self._scripts = script_contents

    def recon_from_paper_text(self, **_kwargs: Any) -> RepoReconResult:
        return RepoReconResult(
            status="OK",
            reason_code=None,
            detail="ok",
            repo=ParsedGitHubRepo(
                owner="example-org",
                repo="eval-repo",
                slug="example-org/eval-repo",
                canonical_url="https://github.com/example-org/eval-repo",
            ),
            default_branch="main",
            commit_sha="b" * 40,
            description="",
            readme="",
            file_tree=("eval.py",),
            script_names=("eval.py",),
            script_contents=self._scripts,
        )


class _FakeLLM:
    def __init__(self, proposals: list[dict[str, Any]]) -> None:
        self._proposals = proposals
        self.model = "fake-model"

    def generate_json(self, _req: LLMRequest) -> LLMResponse:
        return LLMResponse(
            model=self.model,
            prompt_hash="cafebabe",
            data={"proposals": self._proposals},
            raw_text=json.dumps({"proposals": self._proposals}),
            usage=LLMUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20, cost=0.0),
        )

    def usage_summary(self) -> UsageSummary:
        return UsageSummary(
            model=self.model,
            prompt_hash="cafebabe",
            tokens=20,
            cost=0.0,
            prompt_tokens=10,
            completion_tokens=10,
            live_calls=1,
            cached_calls=0,
            replayed_calls=0,
        )


def _run_extract_with_pattern(
    *,
    pattern: str,
    caption: str,
    script_source: str | None,
) -> Any:
    from mesh.extractor import extractor as extractor_mod

    orig = extractor_mod._parse_paper_tables
    extractor_mod._parse_paper_tables = lambda _paper: [_make_table(caption=caption)]
    try:
        scripts = (
            (ScriptFile(path="eval.py", content=script_source),)
            if script_source is not None
            else ()
        )
        proposals = [
            {
                "table_id": "tab:res",
                "row": 1,
                "column": 1,
                "dataset": "DatasetA",
                "metric": "Accuracy",
                "argv": ["python", "eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": pattern},
                "timeout_s": 60,
            }
        ]
        ext = ArxivClaimExtractor(
            fetcher=_FakeFetcher(),  # type: ignore[arg-type]
            recon_client=_FakeRecon(scripts),  # type: ignore[arg-type]
            llm_client=_FakeLLM(proposals),  # type: ignore[arg-type]
            settings=ExtractorSettings(max_claims=3),
        )
        return ext.extract("https://arxiv.org/abs/2401.12345")
    finally:
        extractor_mod._parse_paper_tables = orig


def test_unlabeled_pattern_tightened_to_test_value_via_script_source() -> None:
    script = 'print("Validation Accuracy: {:.4f} Test Accuracy: {:.4f}".format(val_a, test_a))\n'
    claims_file = _run_extract_with_pattern(
        pattern=r"([0-9.]+)",
        caption="Table 1. Test accuracy (%).",
        script_source=script,
    )
    assert len(claims_file.claims) == 1
    assert claims_file.skipped == []
    pat = claims_file.claims[0].entry.output.pattern
    assert pattern_has_text_label(pat)
    sample = "Validation Accuracy: 0.7900 Test Accuracy: 0.8100"
    matches = re.findall(pat, sample)
    assert matches == ["0.8100"]


@pytest.mark.parametrize(
    ("caption", "script_source", "expected_fragment"),
    [
        ("Table 1. Test accuracy (%).", None, "no required text label"),
        ("Table 1. Test accuracy (%).", "x = 1\n", "no required text label"),
        (
            "Table 1. Accuracy (%).",
            'print("Validation Accuracy: {:.4f} Test Accuracy: {:.4f}".format(v, t))\n',
            "ambiguous",
        ),
    ],
)
def test_unlabeled_pattern_moved_to_skipped_when_not_tightenable(
    caption: str,
    script_source: str | None,
    expected_fragment: str,
) -> None:
    claims_file = _run_extract_with_pattern(
        pattern=r"([0-9.]+)",
        caption=caption,
        script_source=script_source,
    )
    assert claims_file.claims == []
    assert len(claims_file.skipped) == 1
    assert claims_file.skipped[0].reason_code == ReasonCode.METRIC_NOT_FOUND
    assert expected_fragment in claims_file.skipped[0].hint


def test_validate_and_refine_rejects_unlabeled_even_with_single_value_print() -> None:
    spec, res = validate_and_refine_output_pattern(
        OutputSpec(kind=OutputKind.REGEX, pattern=r"([0-9.]+)"),
        metric="Score",
        col_label="Main",
        table_caption="Table 1. Main results.",
        script_contents=(ScriptFile(path="run.py", content='print("Loss: {:.3f}".format(l))\n'),),
        argv=["python", "run.py"],
        cwd=".",
    )
    assert spec is None
    assert not res.ok
    assert res.reason_code == ReasonCode.METRIC_NOT_FOUND
    assert "no required text label" in res.reason
