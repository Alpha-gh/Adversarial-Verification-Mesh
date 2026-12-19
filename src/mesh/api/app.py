"""Thin FastAPI wrapper around the mesh orchestrator."""

from __future__ import annotations

import contextlib
from typing import Any, Literal

import yaml
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict

from mesh.orchestrator import (
    BudgetExceededError,
    InvalidInputURLError,
    JobRecord,
    MeshSettings,
    Orchestrator,
    OverlayRecord,
    OverlayTransitionError,
    OverlayValidationError,
    PdfIntakeError,
    PdfTooLargeError,
    PublicConfirmationRequiredError,
    load_settings,
    read_run_events,
    read_status_events,
    read_trace_events,
)

_ALLOWED_YAML_MEDIA_TYPES = frozenset(
    {
        "application/yaml",
        "text/yaml",
        "application/x-yaml",
    }
)


class CreateJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    arxiv_url: str


class JobStatusResponse(BaseModel):
    job_id: str
    arxiv_url: str
    arxiv_id: str
    state: str
    failure_reason: str | None
    approved: bool
    approved_at: str | None
    approved_by: str | None
    dropped_claims: int
    created_at: str
    updated_at: str
    artifact_dir: str
    trace: list[dict[str, str | None]]


class OverlayStatusResponse(BaseModel):
    overlay_id: str
    job_id: str
    claim_id: str
    overlay_hash: str
    state: str
    verdict_path: str | None
    submitted_by: str
    decided_by: str | None
    decision_reason: str | None
    created_at: str
    updated_at: str


class JobOverlaysResponse(BaseModel):
    job_id: str
    overlays: list[OverlayStatusResponse]
    status_log: list[dict[str, Any]]


class JobEventsResponse(BaseModel):
    job_id: str
    since_seq: int | None
    events: list[dict[str, Any]]


def _to_overlay_response(record: OverlayRecord) -> OverlayStatusResponse:
    return OverlayStatusResponse(
        overlay_id=record.overlay_id,
        job_id=record.job_id,
        claim_id=record.claim_id,
        overlay_hash=record.overlay_hash,
        state=record.state,
        verdict_path=record.verdict_path,
        submitted_by=record.submitted_by,
        decided_by=record.decided_by,
        decision_reason=record.decision_reason,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _extract_media_type(request: Request) -> str:
    raw = request.headers.get("content-type", "")
    return raw.split(";", 1)[0].strip().lower()


def _require_yaml_content_type(request: Request, *, allow_empty: bool = False) -> str:
    media_type = _extract_media_type(request)
    if allow_empty and not media_type:
        return ""
    if media_type not in _ALLOWED_YAML_MEDIA_TYPES:
        raise HTTPException(
            status_code=415,
            detail=(
                "Overlay endpoints accept YAML only (application/yaml, text/yaml, "
                f"or application/x-yaml), not {media_type or 'missing content-type'!r}."
            ),
        )
    return media_type


def _parse_optional_decision_yaml(raw_body: bytes) -> dict[str, str]:
    if not raw_body.strip():
        return {}
    try:
        parsed = yaml.safe_load(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid YAML body: {exc}") from exc
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="Decision YAML body must be a mapping.")
    allowed_keys = {"actor", "reason"}
    extra = set(parsed.keys()) - allowed_keys
    if extra:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown key(s) in decision YAML: {sorted(str(k) for k in extra)}",
        )
    return {str(k): str(v) for k, v in parsed.items() if v is not None}


def _to_status_response(job: JobRecord) -> JobStatusResponse:
    return JobStatusResponse(
        job_id=job.job_id,
        arxiv_url=job.arxiv_url,
        arxiv_id=job.arxiv_id,
        state=job.state,
        failure_reason=job.failure_reason,
        approved=job.approved,
        approved_at=job.approved_at,
        approved_by=job.approved_by,
        dropped_claims=job.dropped_claims,
        created_at=job.created_at,
        updated_at=job.updated_at,
        artifact_dir=job.artifact_dir,
        trace=read_trace_events(job.artifacts.trace_path),
    )


def create_app(
    settings: MeshSettings | None = None,
    *,
    orchestrator: Orchestrator | None = None,
) -> FastAPI:
    """Create a FastAPI app wired to the given orchestrator or settings."""
    app = FastAPI(title="mesh API", version="0.1.0")
    orch = orchestrator if orchestrator is not None else Orchestrator(settings or load_settings())
    app.state.orchestrator = orch

    @app.post("/jobs", response_model=JobStatusResponse, status_code=201)
    def create_job(request: CreateJobRequest) -> JobStatusResponse:
        try:
            job = orch.create_job(request.arxiv_url)
        except InvalidInputURLError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with contextlib.suppress(BudgetExceededError):
            orch.extract_job(job.job_id)

        updated = orch.store.require_job(job.job_id)
        return _to_status_response(updated)

    @app.post("/jobs/upload", response_model=JobStatusResponse, status_code=201)
    async def upload_job(
        file: UploadFile = File(...),  # noqa: B008
        arxiv_url: str | None = Form(default=None),
        arxiv_id: str | None = Form(default=None),
        repo_url: str | None = Form(default=None),
        confirm_public: bool = Form(default=False),
    ) -> JobStatusResponse:
        if arxiv_url is not None and arxiv_url.strip():
            raise HTTPException(
                status_code=400,
                detail="Provide exactly one input: either an arXiv URL or a PDF file, not both.",
            )

        max_bytes = orch.settings.pdf.max_bytes
        data = await file.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"PDF file exceeds maximum allowed size (> {max_bytes} bytes).",
            )

        try:
            job, _ = orch.create_job_from_pdf(
                data,
                filename=file.filename or "paper.pdf",
                arxiv_id_override=arxiv_id,
                repo_url=repo_url,
                confirm_public=confirm_public,
            )
        except PdfTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except (InvalidInputURLError, PdfIntakeError, PublicConfirmationRequiredError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with contextlib.suppress(BudgetExceededError):
            orch.extract_job(job.job_id)

        updated = orch.store.require_job(job.job_id)
        return _to_status_response(updated)

    @app.get("/jobs/{job_id}", response_model=JobStatusResponse)
    def get_job(job_id: str) -> JobStatusResponse:
        job = orch.store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
        return _to_status_response(job)

    @app.get("/jobs/{job_id}/events", response_model=JobEventsResponse)
    def get_job_events(
        job_id: str,
        since_seq: int | None = Query(default=None, ge=0),
    ) -> JobEventsResponse:
        job = orch.store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
        events = read_run_events(job.artifacts.events_path, since_seq=since_seq)
        return JobEventsResponse(job_id=job_id, since_seq=since_seq, events=events)

    @app.get("/jobs/{job_id}/report")
    def get_report(
        job_id: str,
        report_format: Literal["md", "html"] = Query(default="md", alias="format"),
    ) -> PlainTextResponse:
        job = orch.store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

        report_path = (
            job.artifacts.report_md_path
            if report_format == "md"
            else job.artifacts.report_html_path
        )
        if not report_path.is_file():
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Report ({report_format}) not available yet for job {job_id} "
                    f"(state={job.state})"
                ),
            )
        media_type = "text/markdown" if report_format == "md" else "text/html"
        return PlainTextResponse(
            content=report_path.read_text(encoding="utf-8"), media_type=media_type
        )

    @app.post(
        "/jobs/{job_id}/overlays",
        response_model=OverlayStatusResponse,
        status_code=201,
    )
    async def submit_overlay_endpoint(
        job_id: str,
        request: Request,
    ) -> OverlayStatusResponse:
        _require_yaml_content_type(request, allow_empty=False)
        raw_bytes = await request.body()
        try:
            raw_yaml = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=400, detail="Overlay YAML must be valid UTF-8."
            ) from exc

        try:
            record = orch.submit_overlay(job_id, raw_yaml, actor="api")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OverlayValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        return _to_overlay_response(record)

    @app.get("/jobs/{job_id}/overlays", response_model=JobOverlaysResponse)
    def list_overlays_endpoint(job_id: str) -> JobOverlaysResponse:
        job = orch.store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
        overlays = [_to_overlay_response(rec) for rec in orch.store.list_overlays(job_id)]
        events = read_status_events(job.artifacts.status_log_path)
        return JobOverlaysResponse(job_id=job_id, overlays=overlays, status_log=events)

    @app.post("/overlays/{overlay_id}/approve", response_model=OverlayStatusResponse)
    async def approve_overlay_endpoint(
        overlay_id: str,
        request: Request,
    ) -> OverlayStatusResponse:
        _require_yaml_content_type(request, allow_empty=True)
        data = _parse_optional_decision_yaml(await request.body())
        actor = data.get("actor", "api-maintainer")
        try:
            record, _ = orch.approve_overlay(overlay_id, actor=actor)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OverlayTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _to_overlay_response(record)

    @app.post("/overlays/{overlay_id}/reject", response_model=OverlayStatusResponse)
    async def reject_overlay_endpoint(
        overlay_id: str,
        request: Request,
    ) -> OverlayStatusResponse:
        _require_yaml_content_type(request, allow_empty=True)
        data = _parse_optional_decision_yaml(await request.body())
        actor = data.get("actor", "api-maintainer")
        reason = data.get("reason", "")
        try:
            record = orch.reject_overlay(overlay_id, actor=actor, reason=reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OverlayTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _to_overlay_response(record)

    return app


app = create_app()
