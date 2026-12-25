"""Integration tests for /api alignment, error contract, CORS, and OpenAPI/events export."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from mesh.api import (
    API_VERSION,
    ERROR_HTTP_STATUS,
    ApiError,
    ApiErrorCode,
    create_app,
    map_exception_to_api_error,
)
from mesh.orchestrator import (
    ApiSettings,
    BudgetExceededError,
    BudgetSettings,
    InvalidInputURLError,
    InvalidPdfError,
    InvalidTransitionError,
    JobState,
    MeshSettings,
    Orchestrator,
    PdfPageLimitError,
    PdfParseTimeoutError,
    PdfSettings,
    PdfTooLargeError,
    PublicConfirmationRequiredError,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
VALID_PDF = REPO_ROOT / "fixtures" / "sample_arxiv_paper.pdf"
NO_STAMP_PDF = REPO_ROOT / "fixtures" / "sample_no_stamp.pdf"


def _make_client(
    tmp_path: Path,
    *,
    api: ApiSettings | None = None,
    budgets: BudgetSettings | None = None,
    pdf: PdfSettings | None = None,
) -> tuple[TestClient, Orchestrator]:
    settings = MeshSettings(
        runs_dir=tmp_path,
        db_path=tmp_path / "mesh.db",
        api=api or ApiSettings(),
        budgets=budgets or BudgetSettings(),
        pdf=pdf or PdfSettings(),
    )
    orch = Orchestrator(settings)
    return TestClient(create_app(settings, orchestrator=orch)), orch


def test_health_and_config_endpoints(tmp_path: Path) -> None:
    client, _ = _make_client(
        tmp_path,
        api=ApiSettings(
            execute_enabled=False,
            upload_enabled=True,
            retention_days=14,
        ),
        pdf=PdfSettings(max_bytes=5 * 1024 * 1024),
    )

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "version": API_VERSION}

    cfg = client.get("/api/config")
    assert cfg.status_code == 200
    assert cfg.json() == {
        "execute_enabled": False,
        "upload_enabled": True,
        "max_upload_mb": 5.0,
        "retention_days": 14,
        "version": API_VERSION,
        "runner_kind": "stub",
        "runner_available": True,
        "runner_detail": None,
    }


def test_cors_only_allows_vite_dev_origin(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    allowed = client.options(
        "/api/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"

    blocked = client.options(
        "/api/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in blocked.headers


def test_jobs_list_pagination_and_filters_plus_extended_status(tmp_path: Path) -> None:
    client, orch = _make_client(tmp_path)

    r1 = client.post(
        "/api/jobs",
        json={
            "arxiv_url": "https://arxiv.org/abs/2401.01234",
            "repo_url": "https://github.com/example-org/meshnet",
            "confirm_public": True,
            "execute": True,
        },
    )
    assert r1.status_code == 201, r1.text
    job1 = r1.json()
    assert job1["state"] == "REPORTED"
    assert job1["source_kind"] == "arxiv"
    assert job1["file_name"] is None
    assert job1["repo"] is not None
    assert job1["primary_verdict"] == "MISMATCH"
    assert job1["verdict_counts"]["MISMATCH"] >= 1
    assert job1["cancelled"] is False
    assert job1["budget"]["llm_tokens_cap"] == orch.settings.budgets.max_llm_tokens
    assert job1["budget"]["llm_cost_cap_usd"] == orch.settings.api.llm_cost_cap_usd
    assert job1["budget"]["wall_time_cap_s"] == orch.settings.budgets.max_wall_s

    r2 = client.post(
        "/api/jobs/upload",
        files={"file": ("journal.pdf", NO_STAMP_PDF.read_bytes(), "application/pdf")},
        data={"confirm_public": "true"},
    )
    assert r2.status_code == 201, r2.text
    job2 = r2.json()
    assert job2["state"] == "AWAITING_APPROVAL"
    assert job2["source_kind"] == "pdf_upload"
    assert job2["file_name"] == "journal.pdf"
    assert job2["primary_verdict"] is None

    listing = client.get("/api/jobs?limit=1&offset=0")
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 2
    assert body["limit"] == 1
    assert body["offset"] == 0
    assert len(body["jobs"]) == 1

    filtered_pdf = client.get("/api/jobs?source_kind=pdf_upload")
    assert filtered_pdf.status_code == 200
    assert filtered_pdf.json()["total"] == 1
    assert filtered_pdf.json()["jobs"][0]["job_id"] == job2["job_id"]

    filtered_state = client.get("/api/jobs?state=REPORTED")
    assert filtered_state.status_code == 200
    assert filtered_state.json()["total"] == 1
    assert filtered_state.json()["jobs"][0]["job_id"] == job1["job_id"]

    bad_state = client.get("/api/jobs?state=BOGUS")
    assert bad_state.status_code == 400
    assert bad_state.json()["code"] == "BAD_STATE"


def test_claims_verdicts_approve_and_cancel_endpoints(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    # Missing job -> 404 JOB_NOT_FOUND across endpoints.
    for path in (
        "/api/jobs/missing/claims",
        "/api/jobs/missing/verdicts",
        "/api/jobs/missing/report",
    ):
        resp = client.get(path)
        assert resp.status_code == 404
        assert resp.json()["code"] == "JOB_NOT_FOUND"

    assert (
        client.post("/api/jobs/missing/approve", json={"selected_claim_ids": ["c1"]}).status_code
        == 404
    )
    assert client.post("/api/jobs/missing/cancel").status_code == 404

    created = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"})
    assert created.status_code == 201
    job_id = created.json()["job_id"]

    # Claims available after extraction; verdicts not yet available -> 409 BAD_STATE.
    claims_resp = client.get(f"/api/jobs/{job_id}/claims")
    assert claims_resp.status_code == 200
    claim_ids = [c["claim_id"] for c in claims_resp.json()["claims"]]
    assert len(claim_ids) >= 1

    not_judged = client.get(f"/api/jobs/{job_id}/verdicts")
    assert not_judged.status_code == 409
    assert not_judged.json()["code"] == "BAD_STATE"

    # Empty or whitespace-only selection -> 400 NO_CLAIMS_SELECTED.
    empty_approve = client.post(
        f"/api/jobs/{job_id}/approve",
        json={"selected_claim_ids": ["", "   "]},
    )
    assert empty_approve.status_code == 400
    assert empty_approve.json()["code"] == "NO_CLAIMS_SELECTED"

    # Valid approve persists selected_claim_ids.
    approved = client.post(
        f"/api/jobs/{job_id}/approve",
        json={"selected_claim_ids": claim_ids[:1], "approved_by": "ui-reviewer"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved"] is True
    assert approved.json()["approved_by"] == "ui-reviewer"
    assert approved.json()["selected_claim_ids"] == claim_ids[:1]

    # Cancel transitions AWAITING_APPROVAL -> CANCELLED and sets cancelled=True.
    cancelled = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["state"] == JobState.CANCELLED.value
    assert cancelled.json()["cancelled"] is True
    assert any(e["to"] == "CANCELLED" for e in cancelled.json()["trace"])

    # Cancelling or approving a terminal job -> 409 BAD_STATE.
    re_cancel = client.post(f"/api/jobs/{job_id}/cancel")
    assert re_cancel.status_code == 409
    assert re_cancel.json()["code"] == "BAD_STATE"

    re_approve = client.post(
        f"/api/jobs/{job_id}/approve",
        json={"selected_claim_ids": claim_ids[:1]},
    )
    assert re_approve.status_code == 409
    assert re_approve.json()["code"] == "BAD_STATE"

    # Executed job returns verdicts JSON.
    done = client.post(
        "/api/jobs",
        json={"arxiv_url": "https://arxiv.org/abs/2401.01234", "execute": True},
    )
    assert done.status_code == 201
    done_id = done.json()["job_id"]
    verdicts_resp = client.get(f"/api/jobs/{done_id}/verdicts")
    assert verdicts_resp.status_code == 200
    assert len(verdicts_resp.json()["verdicts"]) >= 1


def test_feature_flags_and_budget_exceeded_not_suppressed(tmp_path: Path) -> None:
    disabled_client, _ = _make_client(
        tmp_path / "disabled",
        api=ApiSettings(execute_enabled=False, upload_enabled=False),
    )

    exec_off = disabled_client.post(
        "/api/jobs",
        json={"arxiv_url": "https://arxiv.org/abs/2401.01234", "execute": True},
    )
    assert exec_off.status_code == 403
    assert exec_off.json()["code"] == "EXECUTE_DISABLED"

    upload_off = disabled_client.post(
        "/api/jobs/upload",
        files={"file": ("paper.pdf", VALID_PDF.read_bytes(), "application/pdf")},
    )
    assert upload_off.status_code == 403
    assert upload_off.json()["code"] == "UPLOAD_DISABLED"

    # BudgetExceededError must NOT be silently suppressed.
    tiny_budget_client, _ = _make_client(
        tmp_path / "budget",
        budgets=BudgetSettings(max_llm_tokens=1),
    )
    url_over = tiny_budget_client.post(
        "/api/jobs",
        json={"arxiv_url": "https://arxiv.org/abs/2401.01234"},
    )
    assert url_over.status_code == 422
    assert url_over.json()["code"] == "BUDGET_EXCEEDED"

    pdf_over = tiny_budget_client.post(
        "/api/jobs/upload",
        files={"file": ("paper.pdf", VALID_PDF.read_bytes(), "application/pdf")},
    )
    assert pdf_over.status_code == 422
    assert pdf_over.json()["code"] == "BUDGET_EXCEEDED"


def test_all_19_canonical_error_codes_mapped_and_have_status() -> None:
    class PdfScannedError(Exception):
        pass

    class PdfEncryptedError(Exception):
        pass

    class PdfHashMismatchError(Exception):
        pass

    class NoRepoError(Exception):
        pass

    class PrivateRepoError(Exception):
        pass

    class GitHubRateLimitError(Exception):
        pass

    class InvalidArxivInputError(Exception):
        pass

    cases: dict[ApiErrorCode, Exception] = {
        ApiErrorCode.NOT_PDF: InvalidPdfError("missing %PDF magic bytes"),
        ApiErrorCode.FILE_TOO_LARGE: PdfTooLargeError("too large"),
        ApiErrorCode.NOT_ARXIV: InvalidArxivInputError(
            "Only public arxiv.org URLs are allowed, got host 'example.com'"
        ),
        ApiErrorCode.INVALID_URL: InvalidInputURLError("empty url"),
        ApiErrorCode.NO_TEXT_LAYER: PdfScannedError("no text layer"),
        ApiErrorCode.PDF_PARSE_FAILED: PdfParseTimeoutError("timed out"),
        ApiErrorCode.UPLOAD_DISABLED: ApiError(ApiErrorCode.UPLOAD_DISABLED, "off"),
        ApiErrorCode.BUDGET_EXCEEDED: BudgetExceededError("MAX_LLM_TOKENS_EXCEEDED", "over cap"),
        ApiErrorCode.EXECUTE_DISABLED: ApiError(ApiErrorCode.EXECUTE_DISABLED, "off"),
        ApiErrorCode.BAD_STATE: InvalidTransitionError("illegal"),
        ApiErrorCode.JOB_NOT_FOUND: KeyError("Job not found: xyz"),
        ApiErrorCode.PDF_ENCRYPTED: PdfEncryptedError("encrypted"),
        ApiErrorCode.PDF_PAGE_LIMIT: PdfPageLimitError("too many pages"),
        ApiErrorCode.HASH_MISMATCH: PdfHashMismatchError("sha mismatch"),
        ApiErrorCode.NO_REPO: NoRepoError("no repo"),
        ApiErrorCode.PRIVATE_REPO: PrivateRepoError("private"),
        ApiErrorCode.RATE_LIMITED: GitHubRateLimitError("429"),
        ApiErrorCode.NO_CLAIMS_SELECTED: ApiError(ApiErrorCode.NO_CLAIMS_SELECTED, "none"),
        ApiErrorCode.PUBLIC_CONFIRMATION_REQUIRED: PublicConfirmationRequiredError("confirm"),
    }

    assert set(cases.keys()) == set(ApiErrorCode)
    assert set(ERROR_HTTP_STATUS.keys()) == set(ApiErrorCode)

    for expected_code, exc in cases.items():
        mapped = map_exception_to_api_error(exc)
        assert mapped.code == expected_code.value
        assert mapped.status_code == ERROR_HTTP_STATUS[expected_code]
        assert isinstance(mapped.detail, str) and mapped.detail


def test_openapi_and_events_schema_match_committed_files() -> None:
    script_path = REPO_ROOT / "scripts" / "export_api_schemas.py"
    spec = importlib.util.spec_from_file_location("export_api_schemas", script_path)
    assert spec is not None and spec.loader is not None
    mod: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.export_api_schemas(check=True) == []


def test_validation_error_uses_code_detail_envelope(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    resp = client.post("/api/jobs", json={"unknown": 123})
    assert resp.status_code == 422
    payload = resp.json()
    assert set(payload.keys()) == {"code", "detail"}
    assert payload["code"] == "VALIDATION_ERROR"


def test_unexpected_exception_returns_structured_500_and_non_job_keyerror_is_500(
    tmp_path: Path,
) -> None:
    from mesh.api.errors import map_exception_to_api_error

    mapped_key = map_exception_to_api_error(KeyError("/MediaBox"))
    assert mapped_key.code == "INTERNAL_ERROR"
    assert mapped_key.status_code == 500

    class MissingDependencyError(RuntimeError):
        pass

    mapped_dep = map_exception_to_api_error(MissingDependencyError("pdfplumber missing"))
    assert mapped_dep.code == "MISSING_DEPENDENCY"
    assert mapped_dep.status_code == 503

    app, _ = _make_client(tmp_path)

    @app.app.get("/api/_boom")
    def _boom() -> dict[str, str]:
        raise ZeroDivisionError("boom")

    client = TestClient(app.app, raise_server_exceptions=False)
    resp = client.get("/api/_boom")
    assert resp.status_code == 500
    assert resp.json() == {
        "code": "INTERNAL_ERROR",
        "detail": "An unexpected server error occurred.",
    }
