"""Offline tests verifying every rejected proposal is recorded in ClaimsFile.skipped."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mesh.contracts import ReasonCode
from mesh.extractor.extractor import ArxivClaimExtractor, ExtractorSettings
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


def _make_synthetic_table() -> ParsedTable:
    headers = [
        TableCell(
            value=None,
            std=None,
            is_percent=False,
            is_bold=False,
            reported_resolution=None,
            text="Model",
            provenance=CellProvenance(
                table_label="tab:syn",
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
            text="Accuracy",
            provenance=CellProvenance(
                table_label="tab:syn",
                row=0,
                column=1,
                raw_text="Accuracy",
                source_kind="latex",
                page=None,
            ),
            is_header=True,
            confidence=1.0,
        ),
    ]

    def _row(idx: int, name: str, val: float) -> list[TableCell]:
        return [
            TableCell(
                value=None,
                std=None,
                is_percent=False,
                is_bold=False,
                reported_resolution=None,
                text=name,
                provenance=CellProvenance(
                    table_label="tab:syn",
                    row=idx,
                    column=0,
                    raw_text=name,
                    source_kind="latex",
                    page=None,
                ),
                is_header=False,
                confidence=1.0,
            ),
            TableCell(
                value=val,
                std=None,
                is_percent=False,
                is_bold=False,
                reported_resolution=0.001,
                text=f"{val:.3f}",
                provenance=CellProvenance(
                    table_label="tab:syn",
                    row=idx,
                    column=1,
                    raw_text=f"{val:.3f}",
                    source_kind="latex",
                    page=None,
                ),
                is_header=False,
                confidence=1.0,
            ),
        ]

    return ParsedTable(
        table_id="tab:syn",
        label="tab:syn",
        caption="Table 1. Synthetic results.",
        column_headers=[["Model", "Accuracy"]],
        row_headers=["ModelA", "ModelB", "ModelC"],
        rows=[
            headers,
            _row(1, "ModelA", 0.812),
            _row(2, "ModelB", 0.723),
            _row(3, "ModelC", 0.901),
        ],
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
                arxiv_id="2401.99999v1",
                base_id="2401.99999",
                version="v1",
                title="Synthetic Study",
                authors=("Author A",),
                summary="Code at https://github.com/example-org/syn-repo",
            ),
            tex_files={"paper.tex": ""},
            pdf_path=None,
            cache_dir=Path("."),
            from_cache=False,
        )


class _FakeRecon:
    def __init__(self, script_source: str = "") -> None:
        self._script_source = script_source

    def recon_from_paper_text(self, **_kwargs: Any) -> RepoReconResult:
        scripts = (
            (ScriptFile(path="eval.py", content=self._script_source),)
            if self._script_source
            else ()
        )
        return RepoReconResult(
            status="OK",
            reason_code=None,
            detail="ok",
            repo=ParsedGitHubRepo(
                owner="example-org",
                repo="syn-repo",
                slug="example-org/syn-repo",
                canonical_url="https://github.com/example-org/syn-repo",
            ),
            default_branch="main",
            commit_sha="a" * 40,
            description="",
            readme="",
            file_tree=("eval.py",),
            script_names=("eval.py",),
            script_contents=scripts,
        )


class _FakeLLM:
    def __init__(self, proposals: list[Any]) -> None:
        self._proposals = proposals
        self.model = "fake-model"

    def generate_json(self, _req: LLMRequest) -> LLMResponse:
        raw_text = json.dumps({"proposals": self._proposals})
        return LLMResponse(
            model=self.model,
            prompt_hash="deadbeef",
            data={"proposals": self._proposals},
            raw_text=raw_text,
            usage=LLMUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20, cost=0.0),
        )

    def usage_summary(self) -> UsageSummary:
        return UsageSummary(
            model=self.model,
            prompt_hash="deadbeef",
            tokens=20,
            cost=0.0,
            prompt_tokens=10,
            completion_tokens=10,
            live_calls=1,
            cached_calls=0,
            replayed_calls=0,
        )


def test_rejected_proposals_recorded_in_skipped_without_duplicates() -> None:
    # Patch table parsing via monkeypatch-free subclass/override on _parse_paper_tables.
    from mesh.extractor import extractor as extractor_mod

    orig_parse = extractor_mod._parse_paper_tables
    table = _make_synthetic_table()
    extractor_mod._parse_paper_tables = lambda _paper: [table]
    try:
        proposals: list[Any] = [
            "not-a-dict",
            # Missing table -> grounding failed
            {
                "table_id": "Table 99",
                "row": 0,
                "column": 1,
                "dataset": "ds",
                "metric": "Accuracy",
                "argv": ["python", "eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"Test Accuracy:\s*([0-9.]+)"},
                "timeout_s": 60,
            },
            # Disallowed shell executable -> argv rejected
            {
                "table_id": "tab:syn",
                "row": 1,
                "column": 1,
                "dataset": "ds",
                "metric": "Accuracy",
                "argv": ["bash", "-c", "echo hi"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"Test Accuracy:\s*([0-9.]+)"},
                "timeout_s": 60,
            },
            # Invalid regex syntax -> output spec invalid
            {
                "table_id": "tab:syn",
                "row": 1,
                "column": 1,
                "dataset": "ds",
                "metric": "Accuracy",
                "argv": ["python", "eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"Test Accuracy:\s*([0-9.+"},
                "timeout_s": 60,
            },
            # Ambiguous pattern matching two numbers in script print -> output pattern ambiguous
            {
                "table_id": "tab:syn",
                "row": 1,
                "column": 1,
                "dataset": "ds",
                "metric": "Accuracy",
                "argv": ["python", "eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"([0-9.]+)"},
                "timeout_s": 60,
            },
            # Valid claim #1 (kept)
            {
                "table_id": "tab:syn",
                "row": 1,
                "column": 1,
                "dataset": "ds",
                "metric": "Accuracy",
                "argv": ["python", "eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"Test Accuracy:\s*([0-9.]+)"},
                "timeout_s": 60,
            },
            # Exact duplicate of Valid claim #1 (must NOT appear in skipped)
            {
                "table_id": "tab:syn",
                "row": 1,
                "column": 1,
                "dataset": "ds",
                "metric": "Accuracy",
                "argv": ["python", "eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"Test Accuracy:\s*([0-9.]+)"},
                "timeout_s": 60,
            },
            # Valid claim #2 (exceeds max_claims=1 -> "Not selected (claim limit)")
            {
                "table_id": "tab:syn",
                "row": 2,
                "column": 1,
                "dataset": "ds",
                "metric": "Accuracy",
                "argv": ["python", "eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"Test Accuracy:\s*([0-9.]+)"},
                "timeout_s": 60,
            },
        ]

        ext = ArxivClaimExtractor(
            fetcher=_FakeFetcher(),  # type: ignore[arg-type]
            recon_client=_FakeRecon(
                'print("Val Accuracy: {:.3f} Test Accuracy: {:.3f}".format(0.1, 0.2))\n'
            ),  # type: ignore[arg-type]
            llm_client=_FakeLLM(proposals),  # type: ignore[arg-type]
            settings=ExtractorSettings(max_claims=1),
        )
        result = ext.extract("https://arxiv.org/abs/2401.99999")
    finally:
        extractor_mod._parse_paper_tables = orig_parse

    assert len(result.claims) == 1
    assert all(item.reason_code == ReasonCode.METRIC_NOT_FOUND for item in result.skipped)

    hints = [item.hint for item in result.skipped]
    assert any("proposal is not an object" in h for h in hints)
    assert any("grounding failed:" in h and "Table 99" in h for h in hints)
    assert any("argv rejected:" in h for h in hints)
    assert any("output spec invalid:" in h for h in hints)
    assert any("output pattern ambiguous:" in h for h in hints)
    assert any(h.startswith("Not selected (claim limit):") for h in hints)
    assert not any("duplicate claim cell" in h.lower() for h in hints)
    # 5 rejected + 1 claim-limit drop = 6 (duplicate excluded).
    assert len(result.skipped) == 6
