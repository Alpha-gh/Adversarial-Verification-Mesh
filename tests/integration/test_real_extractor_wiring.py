"""Offline integration tests for wiring the real Stage 1 extractor via the stage registry."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mesh.cli import app
from mesh.contracts import ClaimExtractor, PdfClaimExtractor, ReasonCode
from mesh.extractor.extractor import ArxivClaimExtractor
from mesh.ingest.models import (
    CellProvenance,
    FetchedPaper,
    PaperMetadata,
    ParsedGitHubRepo,
    ParsedTable,
    RepoReconResult,
    RequirementFile,
    TableCell,
)
from mesh.ingest.pdf_guard import InspectedPdf
from mesh.llm.models import LLMRequest, LLMResponse, LLMUsage, UsageSummary
from mesh.orchestrator.engine import Orchestrator
from mesh.orchestrator.real_stages import build_extractor
from mesh.orchestrator.settings import (
    DEFAULT_EXTRACTOR_SPEC,
    REAL_EXTRACTOR_SPEC,
    ConfigError,
    MeshSettings,
    StageRegistry,
    load_settings,
    load_stage,
    resolve_extractor_spec,
)
from mesh.orchestrator.stubs import FakeClaimExtractor

REPO_ROOT = Path(__file__).resolve().parents[2]
NO_STAMP_PDF = REPO_ROOT / "fixtures" / "sample_no_stamp.pdf"
SAMPLE_SHA = hashlib.sha256(NO_STAMP_PDF.read_bytes()).hexdigest()
SHORT_SHA = SAMPLE_SHA[:12]


class _FakeFetcher:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def fetch(self, raw_input: str) -> FetchedPaper:
        self.calls.append(raw_input)
        return FetchedPaper(
            metadata=PaperMetadata(
                arxiv_id="2401.01234v2",
                base_id="2401.01234",
                version=2,
                title="Test Real Extractor Paper",
                authors=("Ada Lovelace",),
                summary="We evaluate on CIFAR-10. Code at https://github.com/acme/meshnet.",
            ),
            source_kind="latex",
            tex_files={
                "main.tex": (
                    "\\begin{abstract}Code at https://github.com/acme/meshnet.\\end{abstract}\n"
                    "\\begin{table}\n"
                    "\\caption{Main results}\n"
                    "\\label{tab:main}\n"
                    "\\begin{tabular}{lr}\n"
                    "Model & Acc (\\%) \\\\\n"
                    "ResNet-20 & 91.2 \\\\\n"
                    "\\end{tabular}\n"
                    "\\end{table}\n"
                )
            },
            pdf_path=None,
            cache_dir=Path("unused-cache"),
            from_cache=True,
        )


class _FakeRecon:
    def __init__(self) -> None:
        self.text_calls = 0
        self.repo_calls: list[str] = []

    def _ok(self, url: str = "https://github.com/acme/meshnet") -> RepoReconResult:
        return RepoReconResult(
            status="OK",
            reason_code=None,
            detail="ok",
            repo=ParsedGitHubRepo(
                owner="acme",
                repo="meshnet",
                slug="acme/meshnet",
                canonical_url=url,
            ),
            default_branch="main",
            commit_sha="a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
            readme="Run: python eval.py --dataset cifar10",
            file_tree=("eval.py", "requirements.txt"),
            requirement_files=(RequirementFile(path="requirements.txt", content="torch==2.3.1\n"),),
            script_names=("eval.py",),
        )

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
        self.text_calls += 1
        return self._ok()

    def recon_repo(self, repo_url: str) -> RepoReconResult:
        self.repo_calls.append(repo_url)
        return self._ok(repo_url)


class _FakeLLMClient:
    def __init__(self, *, row: int = 1, column: int = 1) -> None:
        self.calls: list[LLMRequest] = []
        self._row = row
        self._column = column

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request)
        match = re.search(r"Table id='([^']+)'", request.user_prompt)
        table_id = match.group(1) if match else "tab-0"
        proposal = {
            "proposals": [
                {
                    "table_id": table_id,
                    "row": self._row,
                    "column": self._column,
                    "dataset": "CIFAR-10",
                    "metric": "accuracy",
                    "argv": ["python", "eval.py"],
                    "cwd": ".",
                    "output": {"kind": "regex", "pattern": "Test acc: ([0-9.]+)"},
                    "seed": 42,
                    "deterministic": True,
                    "timeout_s": 300,
                }
            ]
        }
        return LLMResponse(
            model="fake-gemini-offline",
            prompt_hash="deadbeef",
            data=proposal,
            raw_text=json.dumps(proposal),
            usage=LLMUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30, cost=0.0),
            from_cache=False,
            from_cassette=True,
        )

    def usage_summary(self) -> UsageSummary:
        return UsageSummary(
            model="fake-gemini-offline",
            prompt_hash="deadbeef",
            tokens=30,
            cost=0.0,
            prompt_tokens=10,
            completion_tokens=20,
            live_calls=0,
            cached_calls=0,
            replayed_calls=1,
        )


def _fake_pdf_inspector(
    pdf_path: Path,
    *,
    source_sha256: str | None = None,
    settings: Any = None,
    extract_tables: bool = True,
) -> InspectedPdf:
    del pdf_path, settings, extract_tables
    table = ParsedTable(
        table_id="tab-0",
        label="Table 1",
        caption="Uploaded PDF results",
        column_headers=[["Acc (%)"]],
        row_headers=["ResNet-20"],
        rows=[
            [
                TableCell(
                    value=91.2,
                    std=None,
                    is_percent=True,
                    is_bold=False,
                    reported_resolution=0.1,
                    text="91.2",
                    provenance=CellProvenance(
                        table_label="Table 1",
                        row=0,
                        column=0,
                        raw_text="91.2",
                        source_kind="pdf",
                        page=1,
                    ),
                    confidence=0.6,
                )
            ]
        ],
        source_kind="pdf",
        confidence=0.6,
        page=1,
    )
    return InspectedPdf(
        sha256=source_sha256 or SAMPLE_SHA,
        size_bytes=NO_STAMP_PDF.stat().st_size,
        page_count=1,
        title="Journal PDF Without Stamp",
        filename=NO_STAMP_PDF.name,
        first_page_text="Results in Table 1.",
        full_text="Results in Table 1.",
        tables=(table,),
    )


def test_default_extractor_stays_stub_and_aliases_resolve() -> None:
    settings = load_settings(env={})
    assert settings.stages.extractor == DEFAULT_EXTRACTOR_SPEC
    assert isinstance(load_stage(settings.stages.extractor, ClaimExtractor), FakeClaimExtractor)  # type: ignore[type-abstract]

    assert resolve_extractor_spec("stub") == DEFAULT_EXTRACTOR_SPEC
    assert resolve_extractor_spec("real") == REAL_EXTRACTOR_SPEC
    assert load_settings(env={"MESH_EXTRACTOR": "real"}).stages.extractor == REAL_EXTRACTOR_SPEC


def test_direct_arxiv_claim_extractor_spec_gives_clear_error() -> None:
    with pytest.raises(ConfigError) as exc_info:
        load_stage("mesh.extractor.extractor:ArxivClaimExtractor", ClaimExtractor)  # type: ignore[type-abstract]
    assert "mesh.orchestrator.real_stages:build_extractor" in str(exc_info.value)


def test_missing_api_key_or_model_gives_short_clear_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("MESH_EXTRACTOR", REAL_EXTRACTOR_SPEC)
    monkeypatch.delenv("MESH_LLM_MODE", raising=False)

    with pytest.raises(ConfigError) as key_exc:
        load_stage(REAL_EXTRACTOR_SPEC, ClaimExtractor)  # type: ignore[type-abstract]
    msg = str(key_exc.value)
    assert "GEMINI_API_KEY" in msg
    assert "MESH_LLM_MODE=replay" in msg

    # CLI exits cleanly with a short error and no Python traceback.
    runner = CliRunner()
    res = runner.invoke(
        app,
        ["extract", "https://arxiv.org/abs/2401.01234", "--runs-dir", str(tmp_path)],
    )
    assert res.exit_code == 1
    assert "GEMINI_API_KEY" in res.output
    assert "Traceback" not in res.output

    # Missing GEMINI_MODEL also fails clearly without mentioning secrets.
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    with pytest.raises(ConfigError) as model_exc:
        build_extractor(env={})
    assert "GEMINI_MODEL" in str(model_exc.value)

    # Invalid MESH_LLM_MODE fails clearly.
    with pytest.raises(ConfigError) as mode_exc:
        build_extractor(env={"GEMINI_MODEL": "gemini-2.5-flash", "MESH_LLM_MODE": "bogus"})
    assert "MESH_LLM_MODE" in str(mode_exc.value)


def test_load_stage_builds_real_extractor_in_replay_mode_without_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("MESH_LLM_MODE", "replay")
    monkeypatch.setenv("MESH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MESH_MAX_CLAIMS", "2")
    monkeypatch.setenv("MESH_MAX_LLM_TOKENS", "5000")

    extractor = load_stage(REAL_EXTRACTOR_SPEC, ClaimExtractor)  # type: ignore[type-abstract]
    assert isinstance(extractor, ArxivClaimExtractor)
    assert isinstance(extractor, ClaimExtractor)
    assert isinstance(extractor, PdfClaimExtractor)


def test_real_extractor_supports_both_arxiv_and_pdf_offline(tmp_path: Path) -> None:
    settings = MeshSettings(
        runs_dir=tmp_path,
        db_path=tmp_path / "mesh.db",
        stages=StageRegistry(extractor=REAL_EXTRACTOR_SPEC),
    )

    # 1. arXiv URL path through Orchestrator -> extract()
    fetcher = _FakeFetcher()
    recon_url = _FakeRecon()
    llm_url = _FakeLLMClient()
    ext_url = build_extractor(
        settings=settings,
        fetcher=fetcher,
        recon_client=recon_url,
        llm_client=llm_url,
    )
    orch_url = Orchestrator(settings, extractor=ext_url)
    job_url = orch_url.create_job("https://arxiv.org/abs/2401.01234v2")
    claims_url = orch_url.extract_job(job_url.job_id)

    assert fetcher.calls == ["https://arxiv.org/abs/2401.01234v2"]
    assert recon_url.text_calls == 1
    assert len(claims_url.claims) == 1
    assert claims_url.schema_version == "1.0"
    assert claims_url.paper.arxiv_id == "2401.01234v2"
    assert claims_url.claims[0].reported == pytest.approx(0.912)

    # 2. Non-arXiv PDF path through Orchestrator -> extract_pdf()
    recon_pdf = _FakeRecon()
    llm_pdf = _FakeLLMClient(row=0, column=0)
    ext_pdf = build_extractor(
        settings=settings,
        fetcher=_FakeFetcher(),
        recon_client=recon_pdf,
        llm_client=llm_pdf,
        pdf_inspector=_fake_pdf_inspector,
    )
    orch_pdf = Orchestrator(settings, extractor=ext_pdf)
    job_pdf, _ = orch_pdf.create_job_from_pdf(
        NO_STAMP_PDF,
        repo_url="https://github.com/acme/journal-repo",
        confirm_public=True,
    )
    claims_pdf = orch_pdf.extract_job(job_pdf.job_id)

    assert recon_pdf.repo_calls == ["https://github.com/acme/journal-repo"]
    assert len(claims_pdf.claims) == 1
    assert claims_pdf.schema_version == "1.1"
    assert claims_pdf.paper.source_sha256 == SAMPLE_SHA
    assert claims_pdf.claims[0].claim_id.startswith(f"pdf:{SHORT_SHA}#")
    assert claims_pdf.skipped == [] or all(
        s.reason_code != ReasonCode.NO_REPO for s in claims_pdf.skipped
    )


def test_pdf_with_arxiv_id_currently_routes_to_arxiv_url(tmp_path: Path) -> None:
    """Locks current routing noted in plan Task 4 (no behavior change made)."""
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    fetcher = _FakeFetcher()
    recon = _FakeRecon()
    ext = build_extractor(
        settings=settings,
        fetcher=fetcher,
        recon_client=recon,
        llm_client=_FakeLLMClient(),
        pdf_inspector=_fake_pdf_inspector,
    )
    orch = Orchestrator(settings, extractor=ext)
    job, _ = orch.create_job_from_pdf(
        NO_STAMP_PDF,
        arxiv_id_override="2401.01234v2",
        repo_url="https://github.com/acme/ignored-repo",
    )
    assert job.source_kind == "arxiv"
    assert job.repo_url == "https://github.com/acme/ignored-repo"

    orch.extract_job(job.job_id)
    assert fetcher.calls == ["https://arxiv.org/abs/2401.01234v2"]
    assert recon.repo_calls == []
    assert recon.text_calls == 1
