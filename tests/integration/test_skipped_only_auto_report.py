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
    assert "- **Paper**: No Repo PDF Paper\n- **Source**: " in md_text
    assert "\n- **Repository**: none provided\n" in md_text
    assert "1 table with 3 numeric values found; none checked (no public repository)" in md_text
    expected_next_step = (
        "Upload the PDF again on Check Paper (/check) and fill in the optional "
        '"Public GitHub repository URL" field to check these values.'
    )
    assert expected_next_step in md_text
    assert "## Tables found (not checked)" in md_text
    assert "## Why nothing was checked" in md_text
    tables_section, why_section = md_text.split("## Why nothing was checked", 1)
    assert "Table 1 <script>alert(1)</script> (page 2): 3 numeric cells" in tables_section
    assert "No public GitHub repository link found in PDF." not in tables_section
    assert "No public GitHub repository link found in PDF." in why_section
    assert "NO_REPO" in why_section
    assert "not a penalty" in why_section
    assert "paper's correctness" in why_section
    for forbidden in (
        "Commands run",
        "Environment",
        "Key packages",
        "Judge version",
        "Log excerpt",
        "Claims & Verdicts",
        "Likely-Cause Hypotheses",
    ):
        assert forbidden not in md_text
    assert find_banned_words(md_text) == []

    html_resp = client.get(f"/api/jobs/{job_id}/report?format=html")
    assert html_resp.status_code == 200, html_resp.text
    html_text = html_resp.text
    assert "Reproducibility report: no code was run" in html_text
    assert (
        '<p class="meta"><strong>Paper:</strong> No Repo PDF Paper</p>\n'
        '  <p class="meta"><strong>Repository:</strong> none provided</p>'
    ) in html_text
    assert "1 table with 3 numeric values found; none checked (no public repository)" in html_text
    assert "<h2>Tables found (not checked)</h2>" in html_text
    assert "<h2>Why nothing was checked</h2>" in html_text
    assert expected_next_step in html_text
    for forbidden in (
        "Commands run",
        "Environment",
        "Key packages",
        "Judge version",
        "Log excerpt",
        "Claims &amp; Verdicts",
        "Likely-Cause Hypotheses",
    ):
        assert forbidden not in html_text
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


def test_no_repo_five_item_report_separates_tables_and_notes(tmp_path: Path) -> None:
    class _FiveItemNoRepoExtractor:
        def extract(self, arxiv_url: str) -> ClaimsFile:
            raise AssertionError("Not used")

        def extract_pdf(
            self,
            pdf_path: Path,
            *,
            repo_url: str | None = None,
            source_sha256: str | None = None,
        ) -> ClaimsFile:
            del pdf_path, repo_url
            return ClaimsFile(
                schema_version="1.1",
                paper=PaperInfo(
                    arxiv_id=None,
                    title="Five Item No Repo Paper",
                    source_kind=PaperSourceKind.PDF_UPLOAD,
                    source_sha256=source_sha256 or ("b" * 64),
                ),
                repo=None,
                claims=[],
                skipped=[
                    SkippedItem(
                        hint=(
                            "No public GitHub repository link found in PDF text. "
                            "(link annotations unreadable on 2 page(s))"
                        ),
                        reason_code=ReasonCode.NO_REPO,
                    ),
                    SkippedItem(
                        hint=(
                            "Table 1: Benchmark results (page 4): 12 numeric cells; "
                            "not checked, no public repo. e.g. Ours | Acc: 88.4"
                        ),
                        reason_code=ReasonCode.NO_REPO,
                    ),
                    SkippedItem(
                        hint=(
                            "Table 2: Ablation study (page 6): 8 numeric cells; "
                            "not checked, no public repo. e.g. Full | F1: 79.2"
                        ),
                        reason_code=ReasonCode.NO_REPO,
                    ),
                    SkippedItem(
                        hint=(
                            "Table 3 (page 8): 5 numeric cells; "
                            "not checked, no public repo. e.g. Base | Score: 61.0"
                        ),
                        reason_code=ReasonCode.NO_REPO,
                    ),
                    SkippedItem(
                        hint="2 other table(s) had no numeric cells.",
                        reason_code=ReasonCode.NO_REPO,
                    ),
                ],
                extraction_trace=ExtractionTrace(model="none", prompt_hash="", tokens=0, cost=0.0),
            )

    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=_FiveItemNoRepoExtractor(), runner=_SpyRunner())
    client = TestClient(create_app(settings, orchestrator=orch))

    resp = client.post(
        "/api/jobs/upload",
        files={"file": ("five_item.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
        data={"confirm_public": "true"},
    )
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["job_id"]
    assert resp.json()["state"] == JobState.REPORTED.value
    assert resp.json()["runner_kind"] == "none"

    verdicts_data = client.get(f"/api/jobs/{job_id}/verdicts").json()
    assert len(verdicts_data["verdicts"]) == 5
    assert all(
        v["verdict"] == "UNVERIFIABLE_NO_ARTIFACTS" and v["reason_code"] == "NO_REPO"
        for v in verdicts_data["verdicts"]
    )

    md_text = client.get(f"/api/jobs/{job_id}/report?format=md").text
    assert "- **Paper**: Five Item No Repo Paper\n- **Source**: " in md_text
    assert "\n- **Repository**: none provided\n" in md_text
    assert "3 tables with 25 numeric values found; none checked (no public repository)" in md_text
    tables_section, why_section = md_text.split("## Why nothing was checked", 1)
    assert "Table 1: Benchmark results (page 4): 12 numeric cells" in tables_section
    assert "Table 2: Ablation study (page 6): 8 numeric cells" in tables_section
    assert "Table 3 (page 8): 5 numeric cells" in tables_section
    assert "No public GitHub repository link found" not in tables_section
    assert "2 other table(s) had no numeric cells." not in tables_section
    assert "No public GitHub repository link found" in why_section
    assert "2 other table(s) had no numeric cells." in why_section
    assert find_banned_words(md_text) == []


def test_build_extractor_upload_no_repo_no_table_writes_verified_quotes_to_report(
    tmp_path: Path,
) -> None:
    import json

    from mesh.ingest.models import RepoReconResult
    from mesh.ingest.pdf_guard import InspectedPdf
    from mesh.llm.models import LLMRequest, LLMResponse, LLMUsage, UsageSummary
    from mesh.orchestrator.real_stages import build_extractor
    from mesh.reporter import TEXT_STATEMENTS_FILENAME

    class _FakeRecon:
        def recon_from_paper_text(self, **_kwargs: object) -> RepoReconResult:
            return RepoReconResult(
                status="NO_REPO",
                reason_code=ReasonCode.NO_REPO,
                detail="No public GitHub repository link found in PDF text.",
            )

    class _FakeLLM:
        def __init__(self) -> None:
            self.calls = 0

        @property
        def model(self) -> str:
            return "gemini-fake"

        def generate_json(self, request: LLMRequest) -> LLMResponse:
            self.calls += 1
            assert request.prompt_name == "claim_statements"
            payload = {
                "title": "Sample ML Paper Without Identifier Stamp",
                "statements": [
                    {
                        "quote": "Sample ML Paper Without Identifier Stamp",
                        "page": 1,
                        "kind": "contribution",
                    }
                ],
            }
            return LLMResponse(
                model=self.model,
                prompt_hash="1" * 64,
                data=payload,
                raw_text=json.dumps(payload),
                usage=LLMUsage(120, 30, 150, 0.0),
                prompt_name=request.prompt_name,
                prompt_version=request.prompt_version,
            )

        def usage_summary(self) -> UsageSummary:
            return UsageSummary(
                self.model,
                "1" * 64 if self.calls else "",
                150 * self.calls,
                0.0,
                120 * self.calls,
                30 * self.calls,
                self.calls,
                0,
                0,
            )

    fake_llm = _FakeLLM()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    extractor = build_extractor(
        settings=settings,
        env={},
        recon_client=_FakeRecon(),
        llm_client=fake_llm,
        pdf_inspector=lambda _p, **_kw: InspectedPdf(
            sha256="f" * 64,
            size_bytes=256,
            page_count=1,
            title="Sample Paper",
            filename="no_repo.pdf",
            first_page_text="Sample Paper\nOur method improves accuracy by 12.5% on benchmark X.",
            full_text="Sample Paper\nOur method improves accuracy by 12.5% on benchmark X.",
            tables=(),
        ),
    )
    orch = Orchestrator(settings, extractor=extractor, runner=_SpyRunner())
    client = TestClient(create_app(settings, orchestrator=orch))

    resp = client.post(
        "/api/jobs/upload",
        files={"file": ("no_repo.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
        data={"confirm_public": "true"},
    )
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["job_id"]
    assert resp.json()["state"] == JobState.REPORTED.value
    assert fake_llm.calls == 1

    # Side file exists under runs/<job_id>/text_statements.json.
    side_file = tmp_path / job_id / TEXT_STATEMENTS_FILENAME
    assert side_file.is_file()

    # Verified quote appears in report.md (NOT "language model not enabled").
    md_text = client.get(f"/api/jobs/{job_id}/report?format=md").text
    assert "## What the paper claims (stated in text, not checked)" in md_text
    assert '1. "Sample ML Paper Without Identifier Stamp" (page 1, contribution)' in md_text
    assert "language model not enabled" not in md_text
    assert "stub extractor in use" not in md_text
    assert "Statements: model call used; 1 proposed, 1 verified" in md_text
