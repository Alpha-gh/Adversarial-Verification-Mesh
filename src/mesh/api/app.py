"""Thin FastAPI wrapper around the mesh orchestrator."""

from __future__ import annotations

import contextlib
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict

from mesh.orchestrator import (
    BudgetExceededError,
    InvalidInputURLError,
    JobRecord,
    MeshSettings,
    Orchestrator,
    PdfIntakeError,
    PdfTooLargeError,
    load_settings,
    read_trace_events,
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
            )
        except PdfTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except (InvalidInputURLError, PdfIntakeError) as exc:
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

    return app


app = create_app()
