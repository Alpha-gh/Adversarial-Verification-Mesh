"""Integration tests for additive non-arXiv PDF upload proposal (v1.1)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

from mesh.api import create_app
from mesh.cli import app
from mesh.contracts import (
    ClaimExtractor,
    ClaimsFile,
    PaperInfo,
    PaperSourceKind,
    PdfClaimExtractor,
    VerdictsFile,
)
from mesh.contracts.export_schema import DEFAULT_SCHEMA_DIR
from mesh.orchestrator import (
    InvalidInputURLError,
    MeshSettings,
    Orchestrator,
    PublicConfirmationRequiredError,
    validate_github_repo_url,
)
from mesh.orchestrator.stubs import FakeClaimExtractor
from mesh.reporter import find_banned_words

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"
NO_STAMP_PDF = FIXTURES_DIR / "sample_no_stamp.pdf"


class SpyPdfExtractor:
    def __init__(self) -> None:
        self.url_calls: list[str] = []
        self.pdf_calls: list[tuple[Path, str | None, str | None]] = []
        self._delegate = FakeClaimExtractor()

    def extract(self, arxiv_url: str) -> ClaimsFile:
        self.url_calls.append(arxiv_url)
        return self._delegate.extract(arxiv_url)

    def extract_pdf(
        self,
        pdf_path: Path,
        *,
        repo_url: str | None = None,
        source_sha256: str | None = None,
    ) -> ClaimsFile:
        self.pdf_calls.append((pdf_path, repo_url, source_sha256))
        return self._delegate.extract_pdf(pdf_path, repo_url=repo_url, source_sha256=source_sha256)


def test_old_and_new_fixtures_validate() -> None:
    claims_schema = json.loads(
        (DEFAULT_SCHEMA_DIR / "claims_file.schema.json").read_text(encoding="utf-8")
    )
    verdicts_schema = json.loads(
        (DEFAULT_SCHEMA_DIR / "verdicts_file.schema.json").read_text(encoding="utf-8")
    )

    # Legacy 1.0 fixtures still validate unchanged.
    old_claims = json.loads((FIXTURES_DIR / "claims.json").read_text(encoding="utf-8"))
    ClaimsFile.model_validate(old_claims)
    jsonschema.validate(instance=old_claims, schema=claims_schema)

    old_verdicts = json.loads((FIXTURES_DIR / "verdicts.json").read_text(encoding="utf-8"))
    VerdictsFile.model_validate(old_verdicts)
    jsonschema.validate(instance=old_verdicts, schema=verdicts_schema)

    # New 1.1 pdf_upload fixture validates.
    pdf_claims = json.loads((FIXTURES_DIR / "claims_pdf_upload.json").read_text(encoding="utf-8"))
    model = ClaimsFile.model_validate(pdf_claims)
    jsonschema.validate(instance=pdf_claims, schema=claims_schema)
    assert model.schema_version == "1.1"
    assert model.paper.source_kind == PaperSourceKind.PDF_UPLOAD
    assert model.paper.arxiv_id is None
    assert model.paper.source_sha256 is not None
    assert model.claims[0].claim_id.startswith("pdf:")

    # pdf_upload without sha256 is rejected.
    with pytest.raises(ValidationError):
        PaperInfo(title="Missing Digest", source_kind=PaperSourceKind.PDF_UPLOAD)

    # Legacy PaperInfo without arxiv_id or source_kind is still rejected.
    with pytest.raises(ValidationError):
        PaperInfo(title="Missing Everything")


def test_fake_extractor_satisfies_both_protocols() -> None:
    stub = FakeClaimExtractor()
    assert isinstance(stub, ClaimExtractor)
    assert isinstance(stub, PdfClaimExtractor)


@pytest.mark.parametrize(
    "bad_repo",
    [
        "",
        "https://gitlab.com/org/repo",
        "https://bitbucket.org/org/repo",
        "/local/path/repo",
        "https://user:pass@github.com/org/repo",
        "https://github.com/only-owner",
        "https://github.com/org/repo?tab=readme",
    ],
)
def test_non_github_repo_url_rejected_before_extractor(tmp_path: Path, bad_repo: str) -> None:
    with pytest.raises(InvalidInputURLError):
        validate_github_repo_url(bad_repo)

    spy = SpyPdfExtractor()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=spy)

    with pytest.raises(InvalidInputURLError):
        orch.create_job_from_pdf(NO_STAMP_PDF, repo_url=bad_repo, confirm_public=True)
    assert spy.url_calls == []
    assert spy.pdf_calls == []


def test_non_arxiv_pdf_requires_confirm_public_and_runs_with_it(tmp_path: Path) -> None:
    spy = SpyPdfExtractor()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=spy)

    # Without --confirm-public: rejected before any extractor call.
    with pytest.raises(PublicConfirmationRequiredError):
        orch.create_job_from_pdf(NO_STAMP_PDF)
    assert spy.url_calls == []
    assert spy.pdf_calls == []

    # With --confirm-public and valid public GitHub repo URL: runs end-to-end.
    expected_sha = hashlib.sha256(NO_STAMP_PDF.read_bytes()).hexdigest()
    short_sha = expected_sha[:12]
    job, intake = orch.create_job_from_pdf(
        NO_STAMP_PDF,
        repo_url="https://github.com/example-org/journal-code.git",
        confirm_public=True,
    )
    assert intake.source_kind == "pdf_upload"
    assert intake.arxiv_id is None
    assert job.repo_url == "https://github.com/example-org/journal-code"

    claims_file = orch.extract_job(job.job_id)
    assert len(spy.pdf_calls) == 1
    assert spy.url_calls == []
    assert claims_file.claims[0].claim_id.startswith(f"pdf:{short_sha}#")
    assert claims_file.repo is not None
    assert claims_file.repo.url == "https://github.com/example-org/journal-code"

    orch.approve_job(job.job_id, approved_by="test")
    verdicts_file = orch.run_job(job.job_id, execute=True)
    assert verdicts_file.arxiv_id is None
    assert verdicts_file.paper_id == f"pdf:{short_sha}"
    assert any(v.claim_id.startswith(f"pdf:{short_sha}#skipped.") for v in verdicts_file.verdicts)

    orch.report_job(job.job_id)
    report_md = job.artifacts.report_md_path.read_text(encoding="utf-8")
    assert f"Source**: uploaded PDF (sha256 {short_sha}...)" in report_md
    assert "arXiv:None" not in report_md
    assert str(NO_STAMP_PDF) not in report_md
    assert NO_STAMP_PDF.name not in report_md
    assert find_banned_words(report_md) == []


def test_cli_non_arxiv_pdf_confirm_public_gate(tmp_path: Path) -> None:
    runner = CliRunner()

    blocked = runner.invoke(
        app,
        ["all", "--pdf", str(NO_STAMP_PDF), "--execute", "--runs-dir", str(tmp_path)],
    )
    assert blocked.exit_code != 0
    assert "--confirm-public" in blocked.output

    bad_repo = runner.invoke(
        app,
        [
            "all",
            "--pdf",
            str(NO_STAMP_PDF),
            "--repo-url",
            "https://gitlab.com/org/repo",
            "--confirm-public",
            "--execute",
            "--runs-dir",
            str(tmp_path),
        ],
    )
    assert bad_repo.exit_code != 0

    ok = runner.invoke(
        app,
        [
            "all",
            "--pdf",
            str(NO_STAMP_PDF),
            "--repo-url",
            "https://github.com/example-org/journal-code",
            "--confirm-public",
            "--execute",
            "--runs-dir",
            str(tmp_path),
        ],
    )
    assert ok.exit_code == 0, ok.output
    job_dir = Path(ok.output.strip())
    short_sha = hashlib.sha256(NO_STAMP_PDF.read_bytes()).hexdigest()[:12]
    report_md = (job_dir / "report.md").read_text(encoding="utf-8")
    assert f"Source**: uploaded PDF (sha256 {short_sha}...)" in report_md


def test_api_non_arxiv_pdf_upload(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    client = TestClient(create_app(settings))

    missing_confirm = client.post(
        "/api/jobs/upload",
        files={"file": ("journal.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
    )
    assert missing_confirm.status_code == 400
    assert missing_confirm.json()["code"] == "PUBLIC_CONFIRMATION_REQUIRED"
    assert "--confirm-public" in missing_confirm.json()["detail"]

    bad_repo = client.post(
        "/api/jobs/upload",
        files={"file": ("journal.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
        data={"confirm_public": "true", "repo_url": "https://gitlab.com/org/repo"},
    )
    assert bad_repo.status_code == 400
    assert bad_repo.json()["code"] == "INVALID_URL"

    accepted = client.post(
        "/api/jobs/upload",
        files={"file": ("journal.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
        data={"confirm_public": "true", "repo_url": "https://github.com/example-org/journal"},
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["state"] == "AWAITING_APPROVAL"
    assert accepted.json()["arxiv_id"].startswith("pdf:")
