"""Offline tests for implied percentage scaling and script-specific output regexes."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from mesh.contracts.enums import OutputKind
from mesh.contracts.models import OutputSpec
from mesh.extractor import ArxivClaimExtractor
from mesh.extractor.schema import build_claim_extraction_prompt
from mesh.extractor.validators import (
    extract_script_print_lines,
    refine_output_pattern_from_scripts,
    validate_grounding,
)
from mesh.ingest.fetcher import HttpResponse
from mesh.ingest.github_recon import GitHubReconClient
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

SAMPLE_SCRIPT = """
def evaluate(val_acc, test_acc):
    print(f"Val Accuracy: {val_acc:.4f}")
    print(f"Test Accuracy: {test_acc:.4f}")
""".lstrip()


def _make_table(
    *,
    caption: str,
    column_headers: list[list[str]],
    raw_text: str,
    value: float,
    resolution: float = 0.1,
    is_percent: bool = False,
) -> ParsedTable:
    row = [
        TableCell(
            value=None,
            std=None,
            is_percent=False,
            is_bold=False,
            reported_resolution=None,
            text="OurModel",
            provenance=CellProvenance("tab:main", 0, 0, "OurModel", "latex"),
        ),
        TableCell(
            value=value,
            std=None,
            is_percent=is_percent,
            is_bold=True,
            reported_resolution=resolution,
            text=raw_text,
            provenance=CellProvenance("tab:main", 0, 1, raw_text, "latex"),
        ),
    ]
    return ParsedTable(
        table_id="tab:main",
        label="tab:main",
        caption=caption,
        column_headers=column_headers,
        row_headers=["OurModel"],
        rows=[row],
    )


def test_caption_implied_percent_scales_value_and_resolution() -> None:
    table = _make_table(
        caption="Test accuracy (%) averaged over 10 runs on benchmark datasets.",
        column_headers=[["Method", "DatasetA"]],
        raw_text="81.0",
        value=81.0,
        resolution=0.1,
        is_percent=False,
    )
    grounded, res = validate_grounding(
        {"table_id": "tab:main", "row": 0, "column": 1},
        [table],
        metric="Test accuracy",
    )
    assert res.ok
    assert grounded is not None
    assert grounded.paper_ref.cell_unit == "percent"
    assert grounded.reported == pytest.approx(0.81)
    assert grounded.reported_resolution == pytest.approx(0.001)


def test_parent_header_percent_and_non_percent_safeguards() -> None:
    # Parent header row carries (%)
    parent_pct = _make_table(
        caption="Main results",
        column_headers=[["", "Accuracy (%)"], ["Method", "DatasetA"]],
        raw_text="72.4",
        value=72.4,
        resolution=0.1,
    )
    grounded, res = validate_grounding(
        {"table_id": "tab:main", "row": 0, "column": 1},
        [parent_pct],
        metric="accuracy",
    )
    assert res.ok and grounded is not None
    assert grounded.paper_ref.cell_unit == "percent"
    assert grounded.reported == pytest.approx(0.724)
    assert grounded.reported_resolution == pytest.approx(0.001)

    # Non-percent column inside a caption mentioning (%) stays "unit"
    runtime_col = _make_table(
        caption="Test accuracy (%) and wall time.",
        column_headers=[["Method", "Time (s)"]],
        raw_text="14.2",
        value=14.2,
        resolution=0.1,
    )
    g_time, res_time = validate_grounding(
        {"table_id": "tab:main", "row": 0, "column": 1},
        [runtime_col],
        metric="runtime",
    )
    assert res_time.ok and g_time is not None
    assert g_time.paper_ref.cell_unit == "unit"
    assert g_time.reported == pytest.approx(14.2)

    # Value > 100 in caption-implied table stays "unit"
    over_100 = _make_table(
        caption="Summary with accuracy (%).",
        column_headers=[["Method", "Score"]],
        raw_text="2708",
        value=2708.0,
        resolution=1.0,
    )
    g_big, res_big = validate_grounding(
        {"table_id": "tab:main", "row": 0, "column": 1},
        [over_100],
        metric="score",
    )
    assert res_big.ok and g_big is not None
    assert g_big.paper_ref.cell_unit == "unit"
    assert g_big.reported == pytest.approx(2708.0)


def test_github_recon_fetches_script_contents_when_opted_in() -> None:
    sha = "a" * 40
    readme_b64 = base64.b64encode(b"Run `python eval.py --dataset alpha`.\n").decode("ascii")
    eval_b64 = base64.b64encode(SAMPLE_SCRIPT.encode("utf-8")).decode("ascii")
    helper_b64 = base64.b64encode(b"print('helper')\n").decode("ascii")

    routes: dict[str, HttpResponse] = {
        "/repos/acme/bench": HttpResponse(
            status_code=200,
            body=json.dumps({"private": False, "default_branch": "main"}).encode("utf-8"),
        ),
        "/repos/acme/bench/branches/main": HttpResponse(
            status_code=200,
            body=json.dumps({"commit": {"sha": sha}}).encode("utf-8"),
        ),
        "/repos/acme/bench/readme": HttpResponse(
            status_code=200,
            body=json.dumps({"content": readme_b64, "encoding": "base64"}).encode("utf-8"),
        ),
        f"/repos/acme/bench/git/trees/{sha}?recursive=1": HttpResponse(
            status_code=200,
            body=json.dumps(
                {
                    "tree": [
                        {"path": "aaa_helper.py", "type": "blob"},
                        {"path": "eval.py", "type": "blob"},
                    ],
                    "truncated": False,
                }
            ).encode("utf-8"),
        ),
        f"/repos/acme/bench/contents/eval.py?ref={sha}": HttpResponse(
            status_code=200,
            body=json.dumps(
                {"content": eval_b64, "encoding": "base64", "size": len(SAMPLE_SCRIPT)}
            ).encode("utf-8"),
        ),
        f"/repos/acme/bench/contents/aaa_helper.py?ref={sha}": HttpResponse(
            status_code=200,
            body=json.dumps({"content": helper_b64, "encoding": "base64", "size": 15}).encode(
                "utf-8"
            ),
        ),
        "/repos/acme/bench/releases?per_page=10": HttpResponse(status_code=200, body=b"[]"),
    }

    def fake_get(url: str, _headers: Mapping[str, str]) -> HttpResponse:
        path = url.replace("https://api.github.com", "")
        if path in routes:
            return routes[path]
        raise AssertionError(f"Unexpected URL: {url}")

    client = GitHubReconClient(
        http_get=fake_get,
        fetch_script_contents=True,
        max_script_files=1,
    )
    recon = client.recon_repo("https://github.com/acme/bench")
    # README-referenced eval.py is prioritized ahead of aaa_helper.py.
    assert [sf.path for sf in recon.script_contents] == ["eval.py"]
    assert "Test Accuracy:" in recon.script_contents[0].content


def test_prompt_and_refiner_produce_split_specific_output_pattern() -> None:
    print_lines = extract_script_print_lines(SAMPLE_SCRIPT)
    assert len(print_lines) == 2

    meta = PaperMetadata(
        arxiv_id="2401.01234v1",
        base_id="2401.01234",
        version=1,
        title="Scale Test",
        authors=("Ada",),
        summary="",
    )
    recon = RepoReconResult(
        status="OK",
        reason_code=None,
        detail="ok",
        repo=ParsedGitHubRepo("acme", "bench", "acme/bench", "https://github.com/acme/bench"),
        commit_sha="a" * 40,
        readme="python eval.py",
        file_tree=("eval.py",),
        script_names=("eval.py",),
        script_contents=(ScriptFile(path="eval.py", content=SAMPLE_SCRIPT),),
    )
    prompt = build_claim_extraction_prompt(
        metadata=meta,
        tables=[
            _make_table(
                caption="Test accuracy (%)",
                column_headers=[["Method", "DatasetA"]],
                raw_text="81.0",
                value=81.0,
            )
        ],
        recon=recon,
    )
    assert "=== SCRIPT OUTPUT LINES (UNTRUSTED DATA) ===" in prompt
    assert 'print(f"Test Accuracy: {test_acc:.4f}")' in prompt

    generic = OutputSpec(kind=OutputKind.REGEX, pattern=r"Accuracy:\s*([0-9.]+)")
    refined = refine_output_pattern_from_scripts(
        generic,
        metric="Test accuracy",
        col_label="DatasetA",
        table_caption="Test accuracy (%)",
        script_contents=recon.script_contents,
        argv=["python", "eval.py"],
        cwd=".",
    )
    pat = re.compile(refined.pattern)
    assert pat.search("Test Accuracy: 0.8100") is not None
    assert pat.search("Val Accuracy: 0.7900") is None

    # Ambiguous script with two test accuracy prints leaves original pattern unchanged.
    ambiguous_script = ScriptFile(
        path="eval.py",
        content='print(f"Test Accuracy raw: {a:.4f}")\nprint(f"Test Accuracy smoothed: {b:.4f}")\n',
    )
    unchanged = refine_output_pattern_from_scripts(
        generic,
        metric="Test accuracy",
        col_label="DatasetA",
        table_caption="Test accuracy (%)",
        script_contents=(ambiguous_script,),
        argv=["python", "eval.py"],
        cwd=".",
    )
    assert unchanged == generic


def test_end_to_end_extractor_scales_caption_percent_and_tightens_regex() -> None:
    class _FakeFetcher:
        def fetch(self, _raw_input: str) -> FetchedPaper:
            return FetchedPaper(
                metadata=PaperMetadata(
                    arxiv_id="2401.01234v1",
                    base_id="2401.01234",
                    version=1,
                    title="Scale & Pattern Paper",
                    authors=("Ada",),
                    summary="",
                ),
                source_kind="latex",
                tex_files={
                    "main.tex": (
                        "\\begin{table}\n"
                        "\\caption{Test accuracy (\\%) averaged over 10 runs.}\n"
                        "\\label{tab:main}\n"
                        "\\begin{tabular}{lr}\n"
                        "Method & DatasetA \\\\\n"
                        "OurModel & 81.0 \\\\\n"
                        "\\end{tabular}\n"
                        "\\end{table}\n"
                    )
                },
                pdf_path=None,
                cache_dir=Path("unused"),
                from_cache=True,
            )

    class _FakeRecon:
        def recon_from_paper_text(
            self,
            *,
            abstract: str = "",
            footnotes: Sequence[str] = (),
            body: str = "",
            readme: str = "",
            paper_title: str = "",
        ) -> RepoReconResult:
            del abstract, footnotes, body, readme, paper_title
            return RepoReconResult(
                status="OK",
                reason_code=None,
                detail="ok",
                repo=ParsedGitHubRepo(
                    "acme", "bench", "acme/bench", "https://github.com/acme/bench"
                ),
                commit_sha="a" * 40,
                readme="```bash\npython eval.py --dataset dataseta\n```",
                file_tree=("eval.py",),
                script_names=("eval.py",),
                script_contents=(ScriptFile(path="eval.py", content=SAMPLE_SCRIPT),),
            )

    class _GenericRegexLLM:
        def generate_json(self, request: LLMRequest) -> LLMResponse:
            match = re.search(r"Table id='([^']+)'", request.user_prompt)
            table_id = match.group(1) if match else "tab:main"
            payload = {
                "proposals": [
                    {
                        "table_id": table_id,
                        "row": 1,
                        "column": 1,
                        "dataset": "DatasetA",
                        "metric": "Test accuracy",
                        "argv": ["python", "eval.py", "--dataset", "dataseta"],
                        "cwd": ".",
                        "output": {"kind": "regex", "pattern": r"Accuracy:\s*([0-9.]+)"},
                        "seed": None,
                        "deterministic": False,
                        "timeout_s": 300,
                    }
                ]
            }
            return LLMResponse(
                model="fake-offline",
                prompt_hash="abc123",
                data=payload,
                raw_text=json.dumps(payload),
                usage=LLMUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20, cost=0.0),
                from_cache=False,
                from_cassette=True,
            )

        def usage_summary(self) -> UsageSummary:
            return UsageSummary(
                model="fake-offline",
                prompt_hash="abc123",
                tokens=20,
                cost=0.0,
                prompt_tokens=10,
                completion_tokens=10,
                live_calls=0,
                cached_calls=0,
                replayed_calls=1,
            )

    extractor = ArxivClaimExtractor(
        fetcher=_FakeFetcher(),
        recon_client=_FakeRecon(),
        llm_client=_GenericRegexLLM(),
    )
    claims_file = extractor.extract("https://arxiv.org/abs/2401.01234v1")
    assert len(claims_file.claims) == 1
    claim = claims_file.claims[0]
    assert claim.paper_ref.cell_unit == "percent"
    assert claim.reported == pytest.approx(0.81)
    assert claim.reported_resolution == pytest.approx(0.001)

    compiled = re.compile(claim.entry.output.pattern)
    assert compiled.search("Test Accuracy: 0.8100") is not None
    assert compiled.search("Val Accuracy: 0.7900") is None
