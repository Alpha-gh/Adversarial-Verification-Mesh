"""Offline tests for preserving documented README CLI flags during Stage 1 extraction."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from mesh.extractor import ArxivClaimExtractor
from mesh.extractor.schema import ContextLimits, build_claim_extraction_prompt
from mesh.extractor.validators import extract_readme_commands, reconcile_argv_with_readme
from mesh.ingest.models import (
    CellProvenance,
    FetchedPaper,
    PaperMetadata,
    ParsedGitHubRepo,
    ParsedTable,
    RepoReconResult,
    TableCell,
)
from mesh.llm.models import LLMRequest, LLMResponse, LLMUsage, UsageSummary

README_FIXTURE = (Path(__file__).parent / "data" / "readme_with_flags.md").read_text(
    encoding="utf-8"
)
FILE_TREE = ("train.py", "setup.py", "requirements.txt")


def _make_recon(readme: str) -> RepoReconResult:
    return RepoReconResult(
        status="OK",
        reason_code=None,
        detail="ok",
        repo=ParsedGitHubRepo(
            owner="acme",
            repo="bench",
            slug="acme/bench",
            canonical_url="https://github.com/acme/bench",
        ),
        default_branch="main",
        commit_sha="a" * 40,
        readme=readme,
        file_tree=FILE_TREE,
        script_names=("train.py",),
    )


def _make_numeric_table() -> ParsedTable:
    headers = [["Method", "Alpha", "Beta", "Gamma"]]
    data_row = [
        TableCell(
            value=None,
            std=None,
            is_percent=False,
            is_bold=False,
            reported_resolution=None,
            text="OurModel",
            provenance=CellProvenance("Table 1", 0, 0, "OurModel", "latex"),
        ),
        TableCell(
            value=81.5,
            std=None,
            is_percent=True,
            is_bold=True,
            reported_resolution=0.1,
            text="81.5%",
            provenance=CellProvenance("Table 1", 0, 1, "81.5%", "latex"),
        ),
        TableCell(
            value=70.2,
            std=None,
            is_percent=True,
            is_bold=True,
            reported_resolution=0.1,
            text="70.2%",
            provenance=CellProvenance("Table 1", 0, 2, "70.2%", "latex"),
        ),
        TableCell(
            value=79.0,
            std=None,
            is_percent=True,
            is_bold=True,
            reported_resolution=0.1,
            text="79.0%",
            provenance=CellProvenance("Table 1", 0, 3, "79.0%", "latex"),
        ),
    ]
    return ParsedTable(
        table_id="tab:results",
        label="Table 1",
        caption="Benchmark results",
        column_headers=headers,
        row_headers=["OurModel"],
        rows=[data_row],
    )


def test_extract_readme_commands_parses_flags_continuations_and_prompted_lines() -> None:
    cmds = extract_readme_commands(README_FIXTURE)
    assert ["python", "train.py", "--dataset", "alpha", "--tuned"] in cmds
    assert ["python", "train.py", "--dataset", "beta", "--tuned", "--epochs", "150"] in cmds
    assert ["python", "train.py", "--dataset", "gamma", "--tuned"] in cmds

    # Prompted lines outside fences are parsed; non-shell fences are ignored.
    extra = (
        "Run it:\n\n"
        "$ python train.py --dataset delta --tuned --lr 0.01\n\n"
        "```python\n"
        "python = 123\n"
        "```\n"
    )
    extra_cmds = extract_readme_commands(extra)
    assert extra_cmds == [["python", "train.py", "--dataset", "delta", "--tuned", "--lr", "0.01"]]


def test_prompt_preserves_readme_commands_past_max_readme_chars() -> None:
    long_readme = ("Intro prose.\n" * 400) + "\n" + README_FIXTURE
    assert len(long_readme) > 4000

    meta = PaperMetadata(
        arxiv_id="2401.01234v1",
        base_id="2401.01234",
        version=1,
        title="Benchmark Paper",
        authors=("Ada",),
        summary="",
    )
    prompt = build_claim_extraction_prompt(
        metadata=meta,
        tables=[_make_numeric_table()],
        recon=_make_recon(long_readme),
        limits=ContextLimits(max_readme_chars=200),
    )

    assert "=== README COMMANDS (UNTRUSTED DATA) ===" in prompt
    assert "python train.py --dataset alpha --tuned" in prompt
    assert "python train.py --dataset beta --tuned --epochs 150" in prompt
    assert "python train.py --dataset gamma --tuned" in prompt
    # Disallowed commands must never surface in the README COMMANDS block.
    commands_section = prompt.split("=== README COMMANDS (UNTRUSTED DATA) ===", 1)[1].split(
        "=== README (UNTRUSTED DATA) ===", 1
    )[0]
    assert "curl" not in commands_section
    assert "evil.example" not in commands_section


def test_reconcile_argv_completes_flags_and_refuses_conflicts_or_ambiguity() -> None:
    assert reconcile_argv_with_readme(
        ["python", "train.py", "--dataset", "alpha"],
        dataset="Alpha",
        readme=README_FIXTURE,
        cwd=".",
        file_tree=FILE_TREE,
    ) == ["python", "train.py", "--dataset", "alpha", "--tuned"]

    assert reconcile_argv_with_readme(
        ["python", "train.py", "--dataset", "beta"],
        dataset="Beta",
        readme=README_FIXTURE,
        cwd=".",
        file_tree=FILE_TREE,
    ) == ["python", "train.py", "--dataset", "beta", "--tuned", "--epochs", "150"]

    assert reconcile_argv_with_readme(
        ["python", "train.py", "--dataset", "gamma"],
        dataset="Gamma",
        readme=README_FIXTURE,
        cwd=".",
        file_tree=FILE_TREE,
    ) == ["python", "train.py", "--dataset", "gamma", "--tuned"]

    # Explicit conflicting flag value is never overwritten.
    assert reconcile_argv_with_readme(
        ["python", "train.py", "--dataset", "beta", "--epochs", "50"],
        dataset="Beta",
        readme=README_FIXTURE,
        cwd=".",
        file_tree=FILE_TREE,
    ) == ["python", "train.py", "--dataset", "beta", "--epochs", "50"]

    # Ambiguous multiple compatible commands leave argv unchanged.
    ambiguous_readme = (
        "```bash\n"
        "python train.py --dataset beta --epochs 100\n"
        "python train.py --dataset beta --epochs 150\n"
        "```\n"
    )
    assert reconcile_argv_with_readme(
        ["python", "train.py", "--dataset", "beta"],
        dataset="Beta",
        readme=ambiguous_readme,
        cwd=".",
        file_tree=FILE_TREE,
    ) == ["python", "train.py", "--dataset", "beta"]

    # Malicious README command with matching script and dataset is rejected by allowlist.
    hostile_readme = (
        "```bash\n"
        "python train.py --dataset alpha --evil $(id)\n"
        "python train.py --dataset alpha --path ../secret\n"
        "python setup.py --dataset alpha --tuned\n"
        "```\n"
    )
    assert reconcile_argv_with_readme(
        ["python", "train.py", "--dataset", "alpha"],
        dataset="Alpha",
        readme=hostile_readme,
        cwd=".",
        file_tree=FILE_TREE,
    ) == ["python", "train.py", "--dataset", "alpha"]


def test_extractor_end_to_end_keeps_documented_flags_from_long_readme() -> None:
    long_readme = ("Intro prose.\n" * 400) + "\n" + README_FIXTURE

    class _FakeFetcher:
        def fetch(self, _raw_input: str) -> FetchedPaper:
            return FetchedPaper(
                metadata=PaperMetadata(
                    arxiv_id="2401.01234v1",
                    base_id="2401.01234",
                    version=1,
                    title="Benchmark Paper",
                    authors=("Ada",),
                    summary="Summary",
                ),
                source_kind="latex",
                tex_files={
                    "main.tex": (
                        "\\begin{table}\n"
                        "\\caption{Benchmark results}\n"
                        "\\label{tab:results}\n"
                        "\\begin{tabular}{lrrr}\n"
                        "Method & Alpha (\\%) & Beta (\\%) & Gamma (\\%) \\\\\n"
                        "OurModel & 81.5 & 70.2 & 79.0 \\\\\n"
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
            return _make_recon(long_readme)

    class _AbbreviatedLLM:
        def __init__(self) -> None:
            self.seen_prompt = ""

        def generate_json(self, request: LLMRequest) -> LLMResponse:
            if request.prompt_name == "claim_statements":
                return LLMResponse(
                    model="fake-offline",
                    prompt_hash="f" * 64,
                    data={"title": "Benchmark Paper", "statements": []},
                    raw_text='{"title": "Benchmark Paper", "statements": []}',
                    usage=LLMUsage(10, 5, 15, 0.0),
                    prompt_name=request.prompt_name,
                    prompt_version=request.prompt_version,
                )
            self.seen_prompt = request.user_prompt
            match = re.search(r"Table id='([^']+)'", request.user_prompt)
            table_id = match.group(1) if match else "tab:results"
            payload = {
                "proposals": [
                    {
                        "table_id": table_id,
                        "row": 1,
                        "column": 1,
                        "dataset": "Alpha",
                        "metric": "accuracy",
                        "argv": ["python", "train.py", "--dataset", "alpha"],
                        "cwd": ".",
                        "output": {"kind": "regex", "pattern": "Accuracy:\\s*([0-9.]+)"},
                        "seed": None,
                        "deterministic": False,
                        "timeout_s": 300,
                    },
                    {
                        "table_id": table_id,
                        "row": 1,
                        "column": 2,
                        "dataset": "Beta",
                        "metric": "accuracy",
                        "argv": ["python", "train.py", "--dataset", "beta"],
                        "cwd": ".",
                        "output": {"kind": "regex", "pattern": "Accuracy:\\s*([0-9.]+)"},
                        "seed": None,
                        "deterministic": False,
                        "timeout_s": 300,
                    },
                    {
                        "table_id": table_id,
                        "row": 1,
                        "column": 3,
                        "dataset": "Gamma",
                        "metric": "accuracy",
                        "argv": ["python", "train.py", "--dataset", "gamma"],
                        "cwd": ".",
                        "output": {"kind": "regex", "pattern": "Accuracy:\\s*([0-9.]+)"},
                        "seed": None,
                        "deterministic": False,
                        "timeout_s": 300,
                    },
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

    llm = _AbbreviatedLLM()
    extractor = ArxivClaimExtractor(
        fetcher=_FakeFetcher(),
        recon_client=_FakeRecon(),
        llm_client=llm,
    )
    claims_file = extractor.extract("https://arxiv.org/abs/2401.01234v1")

    assert "=== README COMMANDS (UNTRUSTED DATA) ===" in llm.seen_prompt
    by_dataset = {c.dataset: c.entry.argv for c in claims_file.claims}
    assert by_dataset == {
        "Alpha": ["python", "train.py", "--dataset", "alpha", "--tuned"],
        "Beta": ["python", "train.py", "--dataset", "beta", "--tuned", "--epochs", "150"],
        "Gamma": ["python", "train.py", "--dataset", "gamma", "--tuned"],
    }
    assert pytest.approx(claims_file.claims[0].reported) == 0.815
