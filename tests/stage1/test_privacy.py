"""Privacy tests: reject non-arXiv/private/malformed inputs before LLM & redact keys."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mesh.contracts.enums import ReasonCode
from mesh.extractor import ArxivClaimExtractor
from mesh.extractor.__main__ import main as cli_main
from mesh.ingest import (
    FetchedPaper,
    GitHubReconClient,
    InvalidArxivInputError,
    InvalidGitHubRepoError,
    PaperMetadata,
    ParsedGitHubRepo,
    RepoReconResult,
    find_official_repo,
    parse_github_repo_url,
)
from mesh.ingest import HttpResponse as IngestHttpResponse
from mesh.llm import (
    GeminiLLMClient,
    LLMRequest,
    LLMResponse,
    LLMSettings,
    LLMUsage,
    UsageSummary,
)
from mesh.llm import HttpResponse as LLMHttpResponse

DATA_DIR = Path(__file__).parent / "data"
SAMPLE_TEX = (DATA_DIR / "sample_paper.tex").read_text(encoding="utf-8")


class _CountingLLM:
    def __init__(self) -> None:
        self.calls = 0

    @property
    def model(self) -> str:
        return "gemini-privacy-test"

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        raise AssertionError("LLM must NOT be called for rejected or private inputs!")

    def usage_summary(self) -> UsageSummary:
        return UsageSummary(
            model=self.model,
            prompt_hash="",
            tokens=0,
            cost=0.0,
            prompt_tokens=0,
            completion_tokens=0,
            live_calls=self.calls,
            cached_calls=0,
            replayed_calls=0,
        )


class _SimpleFetcher:
    def fetch(self, _raw_input: str) -> FetchedPaper:
        meta = PaperMetadata(
            arxiv_id="2401.01234v2",
            base_id="2401.01234",
            version=2,
            title="Privacy Fixture Paper",
            authors=("Ada",),
            summary="See https://github.com/acme-research/secret-mesh.",
        )
        return FetchedPaper(
            metadata=meta,
            source_kind="latex",
            tex_files={"main.tex": SAMPLE_TEX},
            pdf_path=None,
            cache_dir=Path("/tmp/privacy"),
            from_cache=True,
        )


@pytest.mark.parametrize(
    "bad_input",
    [
        "",
        "not-an-arxiv-id",
        "2401.01234v0",
        "https://evil.com/abs/2401.01234",
        "https://github.com/acme/repo",
        "file:///etc/passwd",
        "http://localhost:8000/paper.pdf",
        "https://arxiv.org/abs/2401.01234?token=secret",
    ],
)
def test_non_arxiv_and_malformed_inputs_never_call_llm(bad_input: str) -> None:
    llm = _CountingLLM()
    no_repo = RepoReconResult(status="NO_REPO", reason_code="NO_REPO", detail="none")

    class _NoRecon:
        def recon_from_paper_text(self, **_kwargs: Any) -> RepoReconResult:
            raise AssertionError("Recon must not run for invalid arXiv input.")

    extractor = ArxivClaimExtractor(
        fetcher=_SimpleFetcher(),
        recon_client=_NoRecon(),
        llm_client=llm,
    )
    with pytest.raises(InvalidArxivInputError):
        extractor.extract(bad_input)
    assert llm.calls == 0
    assert no_repo.status == "NO_REPO"


def test_private_github_repo_returns_no_repo_and_never_calls_llm() -> None:
    private_bytes = (DATA_DIR / "github" / "repo_private.json").read_bytes()
    recon_client = GitHubReconClient(
        http_get=lambda _url, _headers: IngestHttpResponse(200, private_bytes)
    )
    table_claim_calls = 0
    statement_calls = 0

    class _StatementsOnlyLLM:
        @property
        def model(self) -> str:
            return "gemini-privacy-test"

        def generate_json(self, request: LLMRequest) -> LLMResponse:
            nonlocal table_claim_calls, statement_calls
            if request.prompt_name != "claim_statements":
                table_claim_calls += 1
                raise AssertionError("Table-claim LLM must NOT be called for private repos!")
            statement_calls += 1
            return LLMResponse(
                model=self.model,
                prompt_hash="0" * 64,
                data={"title": "Privacy Fixture Paper", "statements": []},
                raw_text='{"title": "Privacy Fixture Paper", "statements": []}',
                usage=LLMUsage(10, 5, 15, 0.0),
                prompt_name=request.prompt_name,
                prompt_version=request.prompt_version,
            )

        def usage_summary(self) -> UsageSummary:
            return UsageSummary(
                model=self.model,
                prompt_hash="0" * 64 if statement_calls else "",
                tokens=15 * statement_calls,
                cost=0.0,
                prompt_tokens=10 * statement_calls,
                completion_tokens=5 * statement_calls,
                live_calls=statement_calls,
                cached_calls=0,
                replayed_calls=0,
            )

    extractor = ArxivClaimExtractor(
        fetcher=_SimpleFetcher(),
        recon_client=recon_client,
        llm_client=_StatementsOnlyLLM(),
    )
    result = extractor.extract("2401.01234v2")
    assert result.repo is None
    assert result.claims == []
    assert result.skipped[0].reason_code == ReasonCode.NO_REPO
    assert table_claim_calls == 0
    assert statement_calls == 1


def test_non_github_repo_links_rejected_and_ignored() -> None:
    with pytest.raises(InvalidGitHubRepoError):
        parse_github_repo_url("https://gitlab.com/acme/meshnet")
    assert (
        find_official_repo(
            abstract="Code at https://gitlab.com/acme/meshnet and https://bitbucket.org/a/b."
        )
        is None
    )


def test_api_keys_never_appear_in_claims_dropped_cache_cassette_or_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    gemini_secret = "AIzaSyPRIVACY_TEST_GEMINI_KEY_998877"
    github_secret = "ghp_PRIVACY_TEST_GITHUB_TOKEN_445566"
    monkeypatch.setenv("GEMINI_API_KEY", gemini_secret)
    monkeypatch.setenv("GITHUB_TOKEN", github_secret)

    cache_dir = tmp_path / "llm_cache"
    cassette_path = tmp_path / "recorded_cassette.json"
    out_claims = tmp_path / "out" / "claims.json"

    proposal_payload = {
        "proposals": [
            {
                "table_id": "tab:main",
                "row": 2,
                "column": 1,
                "dataset": "ImageNet",
                "metric": "Acc",
                "argv": ["python", "scripts/eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"Acc: ([0-9.]+)"},
                "timeout_s": 60,
            },
            {
                "table_id": "tab:main",
                "row": 99,
                "column": 1,
                "dataset": "ImageNet",
                "metric": "Acc",
                "argv": ["python", "scripts/eval.py"],
                "cwd": ".",
                "output": {"kind": "regex", "pattern": r"Acc: ([0-9.]+)"},
                "timeout_s": 60,
            },
        ]
    }
    envelope = json.dumps(
        {
            "candidates": [
                {
                    "content": {"parts": [{"text": json.dumps(proposal_payload)}]},
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 200,
                "candidatesTokenCount": 60,
                "totalTokenCount": 260,
            },
        }
    ).encode("utf-8")

    def fake_post(url: str, headers: Mapping[str, str], _body: bytes) -> LLMHttpResponse:
        assert gemini_secret not in url
        assert headers.get("x-goog-api-key") == gemini_secret
        return LLMHttpResponse(200, envelope)

    ok_recon = RepoReconResult(
        status="OK",
        reason_code=None,
        detail="ok",
        repo=ParsedGitHubRepo(
            "acme-research",
            "meshnet",
            "acme-research/meshnet",
            "https://github.com/acme-research/meshnet",
        ),
        commit_sha="a" * 40,
        readme="Run python scripts/eval.py.",
        file_tree=("scripts/eval.py",),
        script_names=("scripts/eval.py",),
    )

    class _StaticRecon:
        def recon_from_paper_text(self, **_kwargs: Any) -> RepoReconResult:
            return ok_recon

    llm_client = GeminiLLMClient(
        LLMSettings(
            model="gemini-privacy-model",
            cache_dir=cache_dir,
            cassette_path=cassette_path,
            mode="record",
        ),
        http_post=fake_post,
    )
    extractor = ArxivClaimExtractor(
        fetcher=_SimpleFetcher(),
        recon_client=_StaticRecon(),
        llm_client=llm_client,
    )

    with caplog.at_level(logging.DEBUG):
        code = cli_main(["2401.01234v2", "--output", str(out_claims)], extractor=extractor)
    assert code == 0

    dropped_path = out_claims.parent / "dropped.json"
    all_files = [out_claims, dropped_path, cassette_path, *cache_dir.rglob("*.json")]
    for file_path in all_files:
        text = file_path.read_text(encoding="utf-8")
        assert gemini_secret not in text, f"Gemini key leaked into {file_path}"
        assert github_secret not in text, f"GitHub token leaked into {file_path}"

    assert gemini_secret not in caplog.text
    assert github_secret not in caplog.text
