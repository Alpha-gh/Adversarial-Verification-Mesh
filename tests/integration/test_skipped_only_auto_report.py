"""Integration tests for auto-reporting skipped-only (claims=[], skipped!= []) jobs."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mesh.api import create_app
from mesh.contracts import (
    ClaimsFile,
    ExtractionTrace,
    PaperInfo,
    PaperSourceKind,
    ReasonCode,
    RunConfig,
    SkippedItem,
    Verdict,
)
from mesh.orchestrator import JobState, MeshSettings, Orchestrator
from mesh.orchestrator.stubs import FakeClaimExtractor
from mesh.reporter import find_banned_words, lint_reporter_assets

REPO_ROOT = Path(__file__).resolve().parents[2]
NO_STAMP_PDF = REPO_ROOT / "fixtures" / "sample_no_stamp.pdf"
VALID_PDF = REPO_ROOT / "fixtures" / "sample_arxiv_paper.pdf"


class _SpyRunner:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, claim: object, run_config: RunConfig) -> Verdict:
        self.calls += 1
        raise AssertionError("Runner must never be invoked for skipped-only jobs.")


class _NoRepoPdfExtractor:
    def extract(self, arxiv_url: str) -> ClaimsFile:
        return ClaimsFile(
            schema_version="1.0",
            paper=PaperInfo(arxiv_id="2401.01234", title="No Repo arXiv Paper"),
            repo=None,
            claims=[],
            skipped=[
                SkippedItem(
                    hint="No public GitHub repository link found in paper.",
                    reason_code=ReasonCode.NO_REPO,
                )
            ],
            extraction_trace=ExtractionTrace(model="none", prompt_hash="", tokens=0, cost=0.0),
        )

    def extract_pdf(
        self,
        pdf_path: Path,
        *,
        repo_url: str | None = None,
        source_sha256: str | None = None,
    ) -> ClaimsFile:
        del pdf_path, repo_url
        sha = source_sha256 or ("a" * 64)
        return ClaimsFile(
            schema_version="1.1",
            paper=PaperInfo(
                arxiv_id=None,
                title="No Repo PDF Paper",
                source_kind=PaperSourceKind.PDF_UPLOAD,
                source_sha256=sha,
            ),
            repo=None,
            claims=[],
            skipped=[
                SkippedItem(
                    hint="No public GitHub repository link found in PDF.",
                    reason_code=ReasonCode.NO_REPO,
                ),
                SkippedItem(
                    hint=(
                        "Table 1 <script>alert(1)</script> (page 2): "
                        "3 numeric cells; not checked, no public repo."
                    ),
                    reason_code=ReasonCode.NO_REPO,
                ),
            ],
            extraction_trace=ExtractionTrace(model="none", prompt_hash="", tokens=0, cost=0.0),
        )


def test_no_repo_pdf_auto_reports_without_approve_or_execution(tmp_path: Path) -> None:
    assert lint_reporter_assets() == []
    spy_runner = _SpyRunner()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=_NoRepoPdfExtractor(), runner=spy_runner)
    client = TestClient(create_app(settings, orchestrator=orch))

    resp = client.post(
        "/api/jobs/upload",
        files={"file": ("no_repo.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
        data={"confirm_public": "true"},
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    job_id = payload["job_id"]
    assert payload["state"] == JobState.REPORTED.value
    assert payload["runner_kind"] == "none"
    assert spy_runner.calls == 0

    # /api/jobs list reflects REPORTED and runner_kind == "none".
    list_resp = client.get("/api/jobs")
    assert list_resp.status_code == 200
    items = list_resp.json()["jobs"]
    assert len(items) == 1
    assert items[0]["job_id"] == job_id
    assert items[0]["state"] == JobState.REPORTED.value
    assert items[0]["runner_kind"] == "none"

    # /verdicts returns both skipped items as UNVERIFIABLE_NO_ARTIFACTS / NO_REPO.
    verdicts_resp = client.get(f"/api/jobs/{job_id}/verdicts")
    assert verdicts_resp.status_code == 200, verdicts_resp.text
    verdicts_data = verdicts_resp.json()
    assert verdicts_data["runner_kind"] == "none"
    assert len(verdicts_data["verdicts"]) == 2
    assert all(
        v["verdict"] == "UNVERIFIABLE_NO_ARTIFACTS" and v["reason_code"] == "NO_REPO"
        for v in verdicts_data["verdicts"]
    )

    # /report returns expected wording and escapes <script> in HTML.
    md_resp = client.get(f"/api/jobs/{job_id}/report?format=md")
    assert md_resp.status_code == 200, md_resp.text
    md_text = md_resp.text
    assert "Reproducibility report: no code was run" in md_text
    assert (
        "0 match, 0 mismatch, 0 build failed, 2 not verifiable (skipped, not a penalty)" in md_text
    )
    assert "Provide the public repository link and re-run to check these values." in md_text
    assert "NO_REPO" in md_text
    assert "No public GitHub repository link found in PDF." in md_text
    assert find_banned_words(md_text) == []

    html_resp = client.get(f"/api/jobs/{job_id}/report?format=html")
    assert html_resp.status_code == 200, html_resp.text
    html_text = html_resp.text
    assert "Reproducibility report: no code was run" in html_text
    assert "0 match, 0 mismatch, 0 build failed, 2 not verifiable (skipped, not a penalty)" in (
        html_text
    )
    assert "Provide the public repository link and re-run to check these values." in html_text
    assert "<script>alert(1)</script>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text

    # Zero execution events recorded.
    events_resp = client.get(f"/api/jobs/{job_id}/events")
    assert events_resp.status_code == 200
    event_types = {e["type"] for e in events_resp.json()["events"]}
    assert "phase_started" not in event_types
    assert "claim_started" not in event_types

    # Trace uses existing transitions only.
    trace_pairs = [(e["from"], e["to"]) for e in payload["trace"]]
    assert ("EXTRACTING", "AWAITING_APPROVAL") in trace_pairs
    assert ("AWAITING_APPROVAL", "RUNNING") in trace_pairs
    assert ("RUNNING", "JUDGED") in trace_pairs
    assert ("JUDGED", "REPORTED") in trace_pairs


def test_arxiv_no_repo_job_also_auto_reports_even_with_execute_true(tmp_path: Path) -> None:
    spy_runner = _SpyRunner()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=_NoRepoPdfExtractor(), runner=spy_runner)
    client = TestClient(create_app(settings, orchestrator=orch))

    resp = client.post(
        "/api/jobs",
        json={"arxiv_url": "https://arxiv.org/abs/2401.01234", "execute": True},
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    assert payload["state"] == JobState.REPORTED.value
    assert payload["runner_kind"] == "none"
    assert spy_runner.calls == 0


def test_runnable_job_still_waits_for_approval(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=FakeClaimExtractor())
    client = TestClient(create_app(settings, orchestrator=orch))

    resp = client.post(
        "/api/jobs/upload",
        files={"file": ("sample_arxiv_paper.pdf", VALID_PDF.read_bytes(), "application/pdf")},
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    assert payload["state"] == JobState.AWAITING_APPROVAL.value
    assert payload["approved"] is False
