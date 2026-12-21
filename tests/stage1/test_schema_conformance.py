"""Validate golden fixtures and extractor output against exported JSON Schemas."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema

from mesh.contracts.models import ClaimsFile
from mesh.extractor import ArxivClaimExtractor
from mesh.ingest import (
    FetchedPaper,
    PaperMetadata,
    ParsedGitHubRepo,
    RepoReconResult,
)
from mesh.llm import LLMRequest, LLMResponse, LLMUsage, UsageSummary

REPO_ROOT = Path(__file__).resolve().parents[2]
CLAIMS_FILE_SCHEMA = json.loads(
    (REPO_ROOT / "contracts" / "schema" / "claims_file.schema.json").read_text(encoding="utf-8")
)
CLAIM_SCHEMA = json.loads(
    (REPO_ROOT / "contracts" / "schema" / "claim.schema.json").read_text(encoding="utf-8")
)
GOLDEN_CLAIMS_PATH = REPO_ROOT / "fixtures" / "claims.json"
SAMPLE_TEX = (Path(__file__).parent / "data" / "sample_paper.tex").read_text(encoding="utf-8")


def test_golden_claims_fixture_matches_exported_json_schema() -> None:
    raw = json.loads(GOLDEN_CLAIMS_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(instance=raw, schema=CLAIMS_FILE_SCHEMA)
    parsed = ClaimsFile.model_validate(raw)
    assert parsed.schema_version == "1.0"
    for claim in parsed.claims:
        jsonschema.validate(instance=claim.model_dump(mode="json"), schema=CLAIM_SCHEMA)


def test_extractor_output_matches_exported_claims_file_schema() -> None:
    class _Fetcher:
        def fetch(self, _url: str) -> FetchedPaper:
            return FetchedPaper(
                metadata=PaperMetadata(
                    arxiv_id="2401.01234v2",
                    base_id="2401.01234",
                    version=2,
                    title="MeshNet",
                    authors=("Ada",),
                    summary="",
                ),
                source_kind="latex",
                tex_files={"main.tex": SAMPLE_TEX},
                pdf_path=None,
                cache_dir=Path("/tmp/schema"),
                from_cache=True,
            )

    class _Recon:
        def recon_from_paper_text(self, **_kwargs: Any) -> RepoReconResult:
            return RepoReconResult(
                status="OK",
                reason_code=None,
                detail="ok",
                repo=ParsedGitHubRepo(
                    "acme", "meshnet", "acme/meshnet", "https://github.com/acme/meshnet"
                ),
                commit_sha="a" * 40,
                readme="Evaluate ImageNet Acc with python scripts/eval.py.",
                file_tree=("scripts/eval.py",),
                script_names=("scripts/eval.py",),
            )

    class _LLM:
        @property
        def model(self) -> str:
            return "gemini-schema-test"

        def generate_json(self, request: LLMRequest) -> LLMResponse:
            payload = {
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
                        "timeout_s": 120,
                    }
                ]
            }
            return LLMResponse(
                model=self.model,
                prompt_hash="abcd" * 16,
                data=payload,
                raw_text=json.dumps(payload),
                usage=LLMUsage(100, 40, 140, 0.0),
                prompt_name=request.prompt_name,
                prompt_version=request.prompt_version,
            )

        def usage_summary(self) -> UsageSummary:
            return UsageSummary(self.model, "abcd" * 16, 140, 0.0, 100, 40, 1, 0, 0)

    extractor = ArxivClaimExtractor(
        fetcher=_Fetcher(),
        recon_client=_Recon(),
        llm_client=_LLM(),
    )
    claims_file = extractor.extract("https://arxiv.org/abs/2401.01234v2")
    dumped = claims_file.model_dump(mode="json")

    jsonschema.validate(instance=dumped, schema=CLAIMS_FILE_SCHEMA)
    assert dumped["schema_version"] == "1.0"
    for claim in dumped["claims"]:
        jsonschema.validate(instance=claim, schema=CLAIM_SCHEMA)
