"""Offline tests for single-line multi-metric print statements and pattern uniqueness."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from mesh.contracts.enums import OutputKind, OutputOccurrence
from mesh.contracts.models import OutputSpec
from mesh.extractor import ArxivClaimExtractor
from mesh.extractor.validators import validate_and_refine_output_pattern
from mesh.ingest.models import (
    FetchedPaper,
    PaperMetadata,
    ParsedGitHubRepo,
    RepoReconResult,
    ScriptFile,
)
from mesh.llm.models import LLMRequest, LLMResponse, LLMUsage, UsageSummary

MULTI_METRIC_SCRIPT = (Path(__file__).parent / "data" / "multi_metric_print.py").read_text(
    encoding="utf-8"
)
SAMPLE_OUTPUT_LINE = "Validation Accuracy: 0.7812 Test Accuracy: 0.8100"
LOOSE_PATTERN = r"(?:Test Accuracy|Accuracy):?\s*([0-9.]+)"


def test_loose_pattern_is_tightened_to_match_only_test_value_on_single_line() -> None:
    # Confirm the original loose pattern really matches BOTH numbers on the sample line.
    assert re.findall(LOOSE_PATTERN, SAMPLE_OUTPUT_LINE) == ["0.7812", "0.8100"]

    loose_spec = OutputSpec(kind=OutputKind.REGEX, pattern=LOOSE_PATTERN)
    assert loose_spec.occurrence == OutputOccurrence.ONLY

    refined, res = validate_and_refine_output_pattern(
        loose_spec,
        metric="Test accuracy",
        col_label="DatasetA",
        table_caption="Test accuracy (%)",
        script_contents=(ScriptFile(path="eval.py", content=MULTI_METRIC_SCRIPT),),
        argv=["python", "eval.py"],
        cwd=".",
    )
    assert res.ok and refined is not None
    assert refined.occurrence == OutputOccurrence.ONLY
    assert re.findall(refined.pattern, SAMPLE_OUTPUT_LINE) == ["0.8100"]


@pytest.mark.parametrize(
    "script_code",
    [
        'print(f"Validation Accuracy: {val:.4f} Test Accuracy: {test:.4f}")\n',
        'print("Validation Accuracy: %.4f Test Accuracy: %.4f" % (val, test))\n',
        'print("Validation Accuracy:", val, "Test Accuracy:", test)\n',
        'logger.info("Validation Accuracy: {:.4f} Test Accuracy: {:.4f}".format(val, test))\n',
    ],
)
def test_tightens_all_single_line_format_styles(script_code: str) -> None:
    loose_spec = OutputSpec(kind=OutputKind.REGEX, pattern=LOOSE_PATTERN)
    refined, res = validate_and_refine_output_pattern(
        loose_spec,
        metric="Test accuracy",
        col_label="DatasetA",
        table_caption="Test accuracy (%)",
        script_contents=(ScriptFile(path="eval.py", content=script_code),),
        argv=["python", "eval.py"],
        cwd=".",
    )
    assert res.ok and refined is not None
    assert re.findall(refined.pattern, SAMPLE_OUTPUT_LINE) == ["0.8100"]


def test_unfixable_ambiguous_pattern_is_rejected() -> None:
    ambiguous_script = ScriptFile(
        path="eval.py",
        content='print("Test Accuracy raw: {:.4f} Test Accuracy avg: {:.4f}".format(a, b))\n',
    )
    loose_spec = OutputSpec(kind=OutputKind.REGEX, pattern=r"Test Accuracy[^0-9]*([0-9.]+)")
    refined, res = validate_and_refine_output_pattern(
        loose_spec,
        metric="Test accuracy",
        col_label="DatasetA",
        table_caption="Test accuracy (%)",
        script_contents=(ambiguous_script,),
        argv=["python", "eval.py"],
        cwd=".",
    )
    assert refined is None
    assert not res.ok
    assert "ambiguous" in res.reason.lower()


def test_missing_script_source_logs_and_does_not_guess(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bare_spec = OutputSpec(kind=OutputKind.REGEX, pattern=r"Accuracy:\s*([0-9.]+)")
    with caplog.at_level(logging.INFO):
        refined, res = validate_and_refine_output_pattern(
            bare_spec,
            metric="Test accuracy",
            col_label="DatasetA",
            table_caption="Test accuracy (%)",
            script_contents=(),
            argv=["python", "eval.py"],
            cwd=".",
        )
    assert res.ok
    assert refined == bare_spec
    assert any("source unavailable" in rec.message.lower() for rec in caplog.records)


def test_extractor_end_to_end_tightens_or_drops_on_single_line_print() -> None:
    class _FakeFetcher:
        def fetch(self, _raw_input: str) -> FetchedPaper:
            return FetchedPaper(
                metadata=PaperMetadata(
                    arxiv_id="2401.01234v1",
                    base_id="2401.01234",
                    version=1,
                    title="Single-Line Print Paper",
                    authors=("Ada",),
                    summary="",
                ),
                source_kind="latex",
                tex_files={
                    "main.tex": (
                        "\\begin{table}\n"
                        "\\caption{Test accuracy (\\%)}\n"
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

    def _make_recon(script_text: str) -> RepoReconResult:
        return RepoReconResult(
            status="OK",
            reason_code=None,
            detail="ok",
            repo=ParsedGitHubRepo("acme", "bench", "acme/bench", "https://github.com/acme/bench"),
            commit_sha="a" * 40,
            readme="```bash\npython eval.py --dataset dataseta\n```",
            file_tree=("eval.py",),
            script_names=("eval.py",),
            script_contents=(ScriptFile(path="eval.py", content=script_text),),
        )

    class _StaticRecon:
        def __init__(self, script_text: str) -> None:
            self._script_text = script_text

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
            return _make_recon(self._script_text)

    class _LoosePatternLLM:
        def __init__(self, pattern: str) -> None:
            self._pattern = pattern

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
                        "output": {"kind": "regex", "pattern": self._pattern},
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

    # Case 1: Tightened to capture only the test value.
    ext_ok = ArxivClaimExtractor(
        fetcher=_FakeFetcher(),
        recon_client=_StaticRecon(MULTI_METRIC_SCRIPT),
        llm_client=_LoosePatternLLM(LOOSE_PATTERN),
    )
    claims = ext_ok.extract("https://arxiv.org/abs/2401.01234v1")
    assert len(claims.claims) == 1
    entry_out = claims.claims[0].entry.output
    assert entry_out.occurrence == OutputOccurrence.ONLY
    assert re.findall(entry_out.pattern, SAMPLE_OUTPUT_LINE) == ["0.8100"]

    # Case 2: Unfixably ambiguous script drops the claim into last_dropped.
    ext_drop = ArxivClaimExtractor(
        fetcher=_FakeFetcher(),
        recon_client=_StaticRecon(
            'print("Test Accuracy A: {:.4f} Test Accuracy B: {:.4f}".format(a, b))\n'
        ),
        llm_client=_LoosePatternLLM(r"Test Accuracy[^0-9]*([0-9.]+)"),
    )
    dropped_claims = ext_drop.extract("https://arxiv.org/abs/2401.01234v1")
    assert dropped_claims.claims == []
    assert len(ext_drop.last_dropped) == 1
    assert "ambiguous" in ext_drop.last_dropped[0].reason.lower()
