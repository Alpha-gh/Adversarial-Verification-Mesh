"""Offline tests for script fetching limits and GitHub rate-limit handling in real_stages."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mesh.contracts import ReasonCode
from mesh.extractor.extractor import ArxivClaimExtractor, ExtractorSettings
from mesh.ingest.fetcher import HttpResponse
from mesh.ingest.models import (
    CellProvenance,
    FetchedPaper,
    PaperMetadata,
    ParsedTable,
    TableCell,
)
from mesh.llm.models import LLMRequest, LLMResponse, LLMUsage, UsageSummary
from mesh.orchestrator.real_stages import (
    DEFAULT_MAX_SCRIPT_BYTES,
    DEFAULT_MAX_SCRIPT_FILES,
    build_extractor,
)


def _json_response(
    status: int,
    payload: Any,
    headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    return HttpResponse(
        status_code=status,
        body=json.dumps(payload).encode("utf-8"),
        content_type="application/json",
        headers=dict(headers or {}),
    )


def _contents_response(text: str) -> HttpResponse:
    raw = text.encode("utf-8")
    return _json_response(
        200,
        {
            "encoding": "base64",
            "size": len(raw),
            "content": base64.b64encode(raw).decode("ascii"),
        },
    )


def test_build_extractor_enables_bounded_script_fetching(tmp_path: Path) -> None:
    class _DummyLLM:
        model = "dummy"

    ext = build_extractor(
        env={"MESH_CACHE_DIR": str(tmp_path)},
        llm_client=_DummyLLM(),
    )
    recon = ext._recon_client
    assert recon._include_script_contents is True
    assert recon._max_script_files == DEFAULT_MAX_SCRIPT_FILES
    assert recon._max_script_bytes == DEFAULT_MAX_SCRIPT_BYTES


def test_script_safe_recon_respects_file_limit_and_handles_rate_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_token = "ghp_super_secret_should_never_log"
    monkeypatch.setenv("GITHUB_TOKEN", secret_token)

    class _DummyLLM:
        model = "dummy"

    ext = build_extractor(
        env={"MESH_CACHE_DIR": str(tmp_path)},
        llm_client=_DummyLLM(),
    )
    recon_cls = type(ext._recon_client)

    tree_blobs = [{"type": "blob", "path": f"script_{i}.py"} for i in range(8)]
    sha = "c" * 40

    def _base_route(url: str) -> HttpResponse | None:
        if url.endswith("/repos/org/proj"):
            return _json_response(200, {"default_branch": "main", "private": False})
        if "/branches/main" in url:
            return _json_response(200, {"commit": {"sha": sha}})
        if url.endswith("/readme"):
            return _contents_response("Run `python script_0.py`.")
        if "/git/trees/" in url:
            return _json_response(200, {"truncated": False, "tree": tree_blobs})
        if "/releases" in url:
            return _json_response(200, [])
        return None

    # 1) Respects max_script_files cap (5 files out of 8).
    fetched_paths: list[str] = []

    def ok_http(url: str, _headers: Mapping[str, str]) -> HttpResponse:
        base = _base_route(url)
        if base is not None:
            return base
        fetched_paths.append(url)
        return _contents_response('print("Test Accuracy: {:.4f}".format(0.9))\n')

    client_ok = recon_cls(
        http_get=ok_http,
        fetch_script_contents=True,
        max_script_files=DEFAULT_MAX_SCRIPT_FILES,
        max_script_bytes=DEFAULT_MAX_SCRIPT_BYTES,
    )
    res_ok = client_ok.recon_repo("https://github.com/org/proj")
    assert res_ok.status == "OK"
    assert len(fetched_paths) == DEFAULT_MAX_SCRIPT_FILES
    assert len(res_ok.script_contents) == DEFAULT_MAX_SCRIPT_FILES

    # 2) Rate limit (HTTP 429) stops script fetching immediately without crashing or leaking token.
    rate_limit_urls: list[str] = []

    def limited_http(url: str, _headers: Mapping[str, str]) -> HttpResponse:
        base = _base_route(url)
        if base is not None:
            return base
        rate_limit_urls.append(url)
        return _json_response(429, {"message": "rate limit"}, headers={"Retry-After": "60"})

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        client_limited = recon_cls(
            http_get=limited_http,
            fetch_script_contents=True,
            max_script_files=DEFAULT_MAX_SCRIPT_FILES,
            max_script_bytes=DEFAULT_MAX_SCRIPT_BYTES,
        )
        res_limited = client_limited.recon_repo("https://github.com/org/proj")

    assert res_limited.status == "OK"
    assert res_limited.script_contents == ()
    assert len(rate_limit_urls) == 1  # stopped after first 429
    assert secret_token not in caplog.text

    # 3) With rate-limited empty script_contents, unlabeled pattern moves to skipped.
    from mesh.extractor import extractor as extractor_mod

    orig_parse = extractor_mod._parse_paper_tables
    table = ParsedTable(
        table_id="tab:1",
        label="tab:1",
        caption="Table 1. Test accuracy (%).",
        column_headers=[["Model", "DS"]],
        row_headers=["M"],
        rows=[
            [
                TableCell(
                    value=None,
                    std=None,
                    is_percent=False,
                    is_bold=False,
                    reported_resolution=None,
                    text="Model",
                    provenance=CellProvenance("tab:1", 0, 0, "Model", "latex", None),
                    is_header=True,
                    confidence=1.0,
                ),
                TableCell(
                    value=None,
                    std=None,
                    is_percent=False,
                    is_bold=False,
                    reported_resolution=None,
                    text="DS",
                    provenance=CellProvenance("tab:1", 0, 1, "DS", "latex", None),
                    is_header=True,
                    confidence=1.0,
                ),
            ],
            [
                TableCell(
                    value=None,
                    std=None,
                    is_percent=False,
                    is_bold=False,
                    reported_resolution=None,
                    text="M",
                    provenance=CellProvenance("tab:1", 1, 0, "M", "latex", None),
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
                    provenance=CellProvenance("tab:1", 1, 1, "81.0", "latex", None),
                    is_header=False,
                    confidence=1.0,
                ),
            ],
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
                    arxiv_id="2401.11111v1",
                    base_id="2401.11111",
                    version="v1",
                    title="Paper",
                    authors=("A",),
                    summary="https://github.com/org/proj",
                ),
                tex_files={"paper.tex": ""},
                pdf_path=None,
                cache_dir=tmp_path,
                from_cache=False,
            )

    class _FakeReconWrapper:
        def recon_from_paper_text(self, **_kwargs: Any) -> Any:
            return res_limited

    class _FakeLLM:
        model = "fake"

        def generate_json(self, _req: LLMRequest) -> LLMResponse:
            payload = {
                "proposals": [
                    {
                        "table_id": "tab:1",
                        "row": 1,
                        "column": 1,
                        "dataset": "DS",
                        "metric": "Accuracy",
                        "argv": ["python", "script_0.py"],
                        "cwd": ".",
                        "output": {"kind": "regex", "pattern": r"([0-9.]+)"},
                        "timeout_s": 60,
                    }
                ]
            }
            return LLMResponse(
                model="fake",
                prompt_hash="abcd",
                data=payload,
                raw_text=json.dumps(payload),
                usage=LLMUsage(10, 10, 20, 0.0),
            )

        def usage_summary(self) -> UsageSummary:
            return UsageSummary("fake", "abcd", 20, 0.0, 10, 10, 1, 0, 0)

    extractor_mod._parse_paper_tables = lambda _paper: [table]
    try:
        out = ArxivClaimExtractor(
            fetcher=_FakeFetcher(),  # type: ignore[arg-type]
            recon_client=_FakeReconWrapper(),  # type: ignore[arg-type]
            llm_client=_FakeLLM(),  # type: ignore[arg-type]
            settings=ExtractorSettings(max_claims=3),
        ).extract("https://arxiv.org/abs/2401.11111")
    finally:
        extractor_mod._parse_paper_tables = orig_parse

    assert out.claims == []
    assert len(out.skipped) == 1
    assert out.skipped[0].reason_code == ReasonCode.METRIC_NOT_FOUND
    assert "no required text label" in out.skipped[0].hint
