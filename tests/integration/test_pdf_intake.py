"""Integration tests for untrusted arXiv PDF intake via orchestrator, CLI, and API."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from mesh.api import create_app
from mesh.cli import app
from mesh.contracts import ClaimsFile
from mesh.orchestrator import (
    InvalidInputURLError,
    InvalidPdfError,
    MeshSettings,
    Orchestrator,
    PdfPageLimitError,
    PdfParseTimeoutError,
    PdfSettings,
    PdfTooLargeError,
    PublicConfirmationRequiredError,
    extract_arxiv_stamp,
    read_trace_events,
    validate_and_inspect_pdf,
)
from mesh.orchestrator import pdf_intake as pdf_intake_mod
from mesh.orchestrator.stubs import FakeClaimExtractor

REPO_ROOT = Path(__file__).resolve().parents[2]
VALID_PDF = REPO_ROOT / "fixtures" / "sample_arxiv_paper.pdf"
NO_STAMP_PDF = REPO_ROOT / "fixtures" / "sample_no_stamp.pdf"


def _build_pdf(text: str, n_pages: int = 1) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii")
    objs: list[bytes] = []
    page_obj_start = 4
    kids = " ".join(f"{page_obj_start + i * 2} 0 R" for i in range(n_pages))
    objs.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objs.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>\nendobj\n".encode("ascii")
    )
    objs.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
    for i in range(n_pages):
        p_num = page_obj_start + i * 2
        c_num = p_num + 1
        body = stream if i == 0 else b"BT /F1 12 Tf 72 720 Td (Page) Tj ET"
        objs.append(
            (
                f"{p_num} 0 obj\n"
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {c_num} 0 R >>\n"
                "endobj\n"
            ).encode("ascii")
        )
        objs.append(
            f"{c_num} 0 obj\n<< /Length {len(body)} >>\nstream\n".encode("ascii")
            + body
            + b"\nendstream\nendobj\n"
        )
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


class SpyExtractor:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def extract(self, arxiv_url: str) -> ClaimsFile:
        self.calls.append(arxiv_url)
        return FakeClaimExtractor().extract(arxiv_url)


def test_extract_arxiv_stamp_modern_and_legacy() -> None:
    assert extract_arxiv_stamp("arXiv:2401.01234v2 [cs.LG] 3 Jan 2024") == "2401.01234v2"
    assert extract_arxiv_stamp("arXiv:hep-th/9901001v1 [hep-th] 2 Jan 1999") == "hep-th/9901001v1"
    assert extract_arxiv_stamp("arXiv:hep-th/9901001") == "hep-th/9901001"
    assert extract_arxiv_stamp("No stamp here") is None


def test_valid_arxiv_pdf_fixture_stores_input_and_sha256(tmp_path: Path) -> None:
    spy = SpyExtractor()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=spy)

    job, intake = orch.create_job_from_pdf(VALID_PDF)
    expected_sha = hashlib.sha256(VALID_PDF.read_bytes()).hexdigest()

    assert intake.arxiv_id == "2401.01234v2"
    assert intake.canonical_url == "https://arxiv.org/abs/2401.01234v2"
    assert intake.sha256 == expected_sha
    assert intake.source == "stamp"

    stored = job.artifacts.input_dir / VALID_PDF.name
    assert stored.is_file()
    assert stored.read_bytes() == VALID_PDF.read_bytes()

    events = read_trace_events(job.artifacts.trace_path)
    assert any(expected_sha in (e["detail"] or "") for e in events)

    orch.extract_job(job.job_id)
    assert spy.calls == ["https://arxiv.org/abs/2401.01234v2"]


def test_pdf_with_no_stamp_rejected_before_extractor(tmp_path: Path) -> None:
    spy = SpyExtractor()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=spy)

    with pytest.raises(PublicConfirmationRequiredError) as exc_info:
        orch.create_job_from_pdf(NO_STAMP_PDF)

    msg = str(exc_info.value)
    assert "--confirm-public" in msg
    assert "--arxiv-id" in msg
    assert spy.calls == []


def test_arxiv_id_override_valid_and_invalid(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings)

    job, intake = orch.create_job_from_pdf(NO_STAMP_PDF, arxiv_id_override="hep-th/9901001")
    assert intake.arxiv_id == "hep-th/9901001"
    assert intake.canonical_url == "https://arxiv.org/abs/hep-th/9901001"
    assert intake.source == "override"
    assert job.arxiv_url == "https://arxiv.org/abs/hep-th/9901001"

    with pytest.raises(InvalidInputURLError):
        orch.create_job_from_pdf(NO_STAMP_PDF, arxiv_id_override="not-a-valid-id")


def test_non_pdf_renamed_pdf_rejected_before_extractor(tmp_path: Path) -> None:
    fake_pdf = tmp_path / "evil.pdf"
    fake_pdf.write_text("not actually a pdf file", encoding="utf-8")

    spy = SpyExtractor()
    settings = MeshSettings(runs_dir=tmp_path / "runs", db_path=tmp_path / "runs" / "mesh.db")
    orch = Orchestrator(settings, extractor=spy)

    with pytest.raises(InvalidPdfError):
        orch.create_job_from_pdf(fake_pdf)
    assert spy.calls == []


def test_oversize_pdf_rejected_before_extractor(tmp_path: Path) -> None:
    spy = SpyExtractor()
    settings = MeshSettings(
        runs_dir=tmp_path,
        db_path=tmp_path / "mesh.db",
        pdf=PdfSettings(max_bytes=100),
    )
    orch = Orchestrator(settings, extractor=spy)

    with pytest.raises(PdfTooLargeError):
        orch.create_job_from_pdf(VALID_PDF)
    assert spy.calls == []


def test_page_count_limit_and_parse_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    three_page = _build_pdf("arXiv:2401.01234v1 [cs.LG]", n_pages=3)
    with pytest.raises(PdfPageLimitError):
        validate_and_inspect_pdf(three_page, pdf_settings=PdfSettings(max_pages=2))

    def slow_reader(data: bytes, *, extract_text: bool) -> tuple[int, str]:
        del data, extract_text
        time.sleep(0.25)
        return 1, "arXiv:2401.01234v1"

    monkeypatch.setattr(pdf_intake_mod, "_read_page_count_and_first_text", slow_reader)
    with pytest.raises(PdfParseTimeoutError):
        validate_and_inspect_pdf(
            VALID_PDF.read_bytes(),
            pdf_settings=PdfSettings(parse_timeout_s=0.05),
        )


def test_cli_pdf_and_mutual_exclusion(tmp_path: Path) -> None:
    runner = CliRunner()

    both = runner.invoke(
        app,
        [
            "all",
            "https://arxiv.org/abs/2401.01234",
            "--pdf",
            str(VALID_PDF),
            "--runs-dir",
            str(tmp_path),
        ],
    )
    assert both.exit_code != 0
    assert "not both" in both.output

    neither = runner.invoke(app, ["extract", "--runs-dir", str(tmp_path)])
    assert neither.exit_code != 0

    override_without_pdf = runner.invoke(
        app,
        [
            "extract",
            "https://arxiv.org/abs/2401.01234",
            "--arxiv-id",
            "2401.01234",
            "--runs-dir",
            str(tmp_path),
        ],
    )
    assert override_without_pdf.exit_code != 0

    ext = runner.invoke(app, ["extract", "--pdf", str(VALID_PDF), "--runs-dir", str(tmp_path)])
    assert ext.exit_code == 0, ext.output
    assert "AWAITING_APPROVAL" in ext.output

    done = runner.invoke(
        app, ["all", "--pdf", str(VALID_PDF), "--execute", "--runs-dir", str(tmp_path)]
    )
    assert done.exit_code == 0, done.output
    job_dir = Path(done.output.strip())
    assert (job_dir / "input" / VALID_PDF.name).is_file()
    assert (job_dir / "claims.json").is_file()
    assert (job_dir / "verdicts.json").is_file()
    assert (job_dir / "report.md").is_file()
    assert (job_dir / "report.html").is_file()
    trace = read_trace_events(job_dir / "trace.jsonl")
    expected_sha = hashlib.sha256(VALID_PDF.read_bytes()).hexdigest()
    assert any(expected_sha in (e["detail"] or "") for e in trace)


def test_api_multipart_pdf_upload(tmp_path: Path) -> None:
    settings = MeshSettings(
        runs_dir=tmp_path,
        db_path=tmp_path / "mesh.db",
        pdf=PdfSettings(max_bytes=10_000),
    )
    app_instance = create_app(settings)
    client = TestClient(app_instance)

    # Valid arXiv PDF upload
    resp = client.post(
        "/api/jobs/upload",
        files={"file": ("sample_arxiv_paper.pdf", VALID_PDF.read_bytes(), "application/pdf")},
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    assert payload["state"] == "AWAITING_APPROVAL"
    assert payload["arxiv_id"] == "2401.01234v2"
    expected_sha = hashlib.sha256(VALID_PDF.read_bytes()).hexdigest()
    assert any(expected_sha in (e["detail"] or "") for e in payload["trace"])

    # No-stamp PDF rejected
    no_stamp = client.post(
        "/api/jobs/upload",
        files={"file": ("no_stamp.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
    )
    assert no_stamp.status_code == 400
    assert no_stamp.json()["code"] == "PUBLIC_CONFIRMATION_REQUIRED"
    assert "--arxiv-id" in no_stamp.json()["detail"]

    # No-stamp PDF accepted with valid arxiv_id override
    overridden = client.post(
        "/api/jobs/upload",
        files={"file": ("no_stamp.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
        data={"arxiv_id": "2401.01234"},
    )
    assert overridden.status_code == 201, overridden.text
    assert overridden.json()["arxiv_id"] == "2401.01234"

    # Non-PDF rejected
    fake = client.post(
        "/api/jobs/upload",
        files={"file": ("evil.pdf", b"not a pdf", "application/pdf")},
    )
    assert fake.status_code == 400
    assert fake.json()["code"] == "NOT_PDF"

    # Both file and arxiv_url rejected
    both = client.post(
        "/api/jobs/upload",
        files={"file": ("sample_arxiv_paper.pdf", VALID_PDF.read_bytes(), "application/pdf")},
        data={"arxiv_url": "https://arxiv.org/abs/2401.01234"},
    )
    assert both.status_code == 400
    assert both.json()["code"] == "INVALID_URL"

    # Oversize rejected with 413
    oversize = client.post(
        "/api/jobs/upload",
        files={"file": ("big.pdf", b"%PDF-1.4\n" + b"0" * 10_005, "application/pdf")},
    )
    assert oversize.status_code == 413
    assert oversize.json()["code"] == "FILE_TOO_LARGE"


def test_default_parse_timeout_matches_stage1_and_unexpected_parser_errors_return_400(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert PdfSettings().parse_timeout_s == 15.0

    def broken_key_error(data: bytes, *, extract_text: bool) -> tuple[int, str]:
        del data, extract_text
        raise KeyError("/MediaBox")

    monkeypatch.setattr(pdf_intake_mod, "_read_page_count_and_first_text", broken_key_error)
    with pytest.raises(InvalidPdfError, match="KeyError"):
        validate_and_inspect_pdf(VALID_PDF.read_bytes())

    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    client = TestClient(create_app(settings))
    resp = client.post(
        "/api/jobs/upload",
        files={"file": ("weird.pdf", VALID_PDF.read_bytes(), "application/pdf")},
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["code"] == "PDF_PARSE_FAILED"
    assert "KeyError" in body["detail"]
