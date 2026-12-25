"""FastAPI wrapper around the mesh orchestrator mounted under /api."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any, Literal

import yaml
from fastapi import APIRouter, FastAPI, File, Form, Header, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from mesh.api.errors import (
    ApiError,
    ApiErrorCode,
    ApiErrorResponse,
    map_exception_to_api_error,
    register_exception_handlers,
)
from mesh.contracts import ClaimsFile, VerdictKind
from mesh.orchestrator import (
    EVAL_REPORT_FILENAME,
    OVERLAY_VERDICT_FILENAME,
    BinaryRepoFileError,
    ConfigError,
    InvalidCommitShaError,
    InvalidRepoPathError,
    JobRecord,
    JobRunLock,
    JobState,
    MeshSettings,
    Orchestrator,
    OverlayRecord,
    OverlayValidationError,
    RepoPreviewFetchError,
    RepoPreviewRateLimitError,
    build_source_tables,
    check_docker_available,
    classify_runner_kind,
    fetch_github_repo_file_preview,
    inspect_job_missing_deps,
    load_benchmark_response,
    load_settings,
    parse_overlay_yaml,
    read_repo_file_preview,
    read_run_events,
    read_status_events,
    read_trace_events,
    redact_env_map,
    validate_repo_relative_path,
)

logger = logging.getLogger(__name__)

API_VERSION = "0.1.0"
API_PREFIX = "/api"

_ALLOWED_YAML_MEDIA_TYPES = frozenset(
    {
        "application/yaml",
        "text/yaml",
        "application/x-yaml",
    }
)

_PRIMARY_VERDICT_PRIORITY: tuple[str, ...] = (
    VerdictKind.MISMATCH.value,
    VerdictKind.BUILD_FAILED.value,
    VerdictKind.UNVERIFIABLE_NO_ARTIFACTS.value,
    VerdictKind.MATCH_WITHIN_TOLERANCE.value,
)


class HealthResponse(BaseModel):
    status: str
    version: str


class ConfigResponse(BaseModel):
    execute_enabled: bool
    upload_enabled: bool
    max_upload_mb: float
    retention_days: int
    version: str
    runner_kind: str
    runner_available: bool
    runner_detail: str | None = None


class CreateJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    arxiv_url: str
    repo_url: str | None = None
    confirm_public: bool = False
    execute: bool = False


class ApproveJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selected_claim_ids: list[str] = Field(default_factory=list)
    approved_by: str = "api"
    install_missing_deps: bool = False


class MissingDepItemResponse(BaseModel):
    import_name: str
    package_spec: str | None = None
    package_name: str | None = None
    installable: bool
    reason: str | None = None
    referenced_in: list[str] = Field(default_factory=list)
    claim_ids: list[str] = Field(default_factory=list)


class MissingDepsResponse(BaseModel):
    job_id: str
    status: str
    error: str | None = None
    manifests_found: list[str] = Field(default_factory=list)
    inspected_files: list[str] = Field(default_factory=list)
    items: list[MissingDepItemResponse] = Field(default_factory=list)
    installable_specs: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class JobBudgetResponse(BaseModel):
    llm_tokens_used: int
    llm_tokens_cap: int
    llm_cost_usd: float
    llm_cost_cap_usd: float
    wall_time_cap_s: float
    max_claims: int
    dropped_claims: int


class JobStatusResponse(BaseModel):
    job_id: str
    arxiv_url: str
    arxiv_id: str
    source_kind: str
    file_name: str | None
    repo: dict[str, Any] | None
    state: str
    failure_reason: str | None
    approved: bool
    approved_at: str | None
    approved_by: str | None
    selected_claim_ids: list[str]
    cancelled: bool
    dropped_claims: int
    primary_verdict: str | None
    verdict_counts: dict[str, int]
    runner_kind: str = "unknown"
    install_missing_deps: bool = False
    added_dependencies: list[str] = Field(default_factory=list)
    added_versions: dict[str, str] = Field(default_factory=dict)
    budget: JobBudgetResponse
    created_at: str
    updated_at: str
    artifact_dir: str
    trace: list[dict[str, str | None]]


class JobListResponse(BaseModel):
    jobs: list[JobStatusResponse]
    total: int
    limit: int
    offset: int


class OverlayStatusResponse(BaseModel):
    overlay_id: str
    job_id: str
    claim_id: str
    overlay_hash: str
    state: str
    verdict_path: str | None
    original_verdict_ref: str
    new_verdict_ref: str | None
    runner_kind: str = "unknown"
    extra_flags: list[str]
    dep_pins: list[str]
    env_vars: dict[str, str]
    submitted_by: str
    decided_by: str | None
    decision_reason: str | None
    created_at: str
    updated_at: str


class SourceTableCellResponse(BaseModel):
    row: int
    col: int
    text: str
    is_bold: bool = False
    claim_id: str | None = None


class SourceTableGridResponse(BaseModel):
    table_id: str
    label: str
    caption: str
    column_headers: list[str]
    row_headers: list[str]
    cells: list[SourceTableCellResponse]


class SourceTablesResponse(BaseModel):
    job_id: str
    tables: list[SourceTableGridResponse]


class RepoFilePreviewResponse(BaseModel):
    job_id: str
    path: str
    commit: str
    repo_url: str
    content: str
    truncated: bool


class BenchmarkMetricsResponse(BaseModel):
    true_mismatch_recall: float | Literal["n/a"]
    false_alarm_rate: float | Literal["n/a"]
    build_recovery_rate: float | Literal["n/a"]
    mean_cost_usd: float | Literal["n/a"]
    mean_runtime_s: float | Literal["n/a"]


class BenchmarkResponse(BaseModel):
    metrics: BenchmarkMetricsResponse | None
    confusion_matrix: dict[str, dict[str, int]] | None
    cases: list[dict[str, Any]]
    ran_at: str | None
    is_demo: bool


class JobOverlaysResponse(BaseModel):
    job_id: str
    overlays: list[OverlayStatusResponse]
    status_log: list[dict[str, Any]]


class JobEventsResponse(BaseModel):
    job_id: str
    since_seq: int | None
    events: list[dict[str, Any]]


def _to_overlay_response(record: OverlayRecord) -> OverlayStatusResponse:
    extra_flags: list[str] = []
    dep_pins: list[str] = []
    env_vars: dict[str, str] = {}
    overlay_file = Path(record.overlay_path)
    if overlay_file.is_file():
        try:
            spec = parse_overlay_yaml(overlay_file.read_bytes().decode("utf-8"))
            extra_flags = list(spec.extra_flags)
            dep_pins = list(spec.dependency_pins)
            env_vars = redact_env_map(spec.env)
        except (OSError, UnicodeDecodeError, OverlayValidationError):
            pass

    original_ref = f"verdicts.json#{record.claim_id}"
    new_ref = (
        f"overlays/{record.overlay_id}/{OVERLAY_VERDICT_FILENAME}#{record.claim_id}"
        if record.verdict_path
        else None
    )
    return OverlayStatusResponse(
        overlay_id=record.overlay_id,
        job_id=record.job_id,
        claim_id=record.claim_id,
        overlay_hash=record.overlay_hash,
        state=record.state,
        verdict_path=record.verdict_path,
        original_verdict_ref=original_ref,
        new_verdict_ref=new_ref,
        runner_kind=record.runner_kind or "unknown",
        extra_flags=extra_flags,
        dep_pins=dep_pins,
        env_vars=env_vars,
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
        raise ApiError(
            "UNSUPPORTED_MEDIA_TYPE",
            (
                "Overlay endpoints accept YAML only (application/yaml, text/yaml, "
                f"or application/x-yaml), not {media_type or 'missing content-type'!r}."
            ),
            status_code=415,
        )
    return media_type


def _parse_optional_decision_yaml(raw_body: bytes) -> dict[str, str]:
    if not raw_body.strip():
        return {}
    try:
        parsed = yaml.safe_load(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ApiError("INVALID_YAML", f"Invalid YAML body: {exc}", status_code=400) from exc
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise ApiError("INVALID_YAML", "Decision YAML body must be a mapping.", status_code=400)
    allowed_keys = {"actor", "reason"}
    extra = set(parsed.keys()) - allowed_keys
    if extra:
        raise ApiError(
            "INVALID_YAML",
            f"Unknown key(s) in decision YAML: {sorted(str(k) for k in extra)}",
            status_code=400,
        )
    return {str(k): str(v) for k, v in parsed.items() if v is not None}


def _read_json_file_if_present(path_str: Any) -> dict[str, Any] | None:
    if not path_str.is_file():
        return None
    try:
        raw = json.loads(path_str.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def _compute_verdict_summary(
    verdicts_data: dict[str, Any] | None,
) -> tuple[dict[str, int], str | None]:
    counts: dict[str, int] = {kind.value: 0 for kind in VerdictKind}
    if not verdicts_data:
        return counts, None
    items = verdicts_data.get("verdicts")
    if not isinstance(items, list):
        return counts, None
    for item in items:
        if not isinstance(item, dict):
            continue
        label = item.get("verdict")
        if isinstance(label, str) and label in counts:
            counts[label] += 1
    primary: str | None = None
    for candidate in _PRIMARY_VERDICT_PRIORITY:
        if counts.get(candidate, 0) > 0:
            primary = candidate
            break
    return counts, primary


def _resolve_input_filename(job: JobRecord) -> str | None:
    input_dir = job.artifacts.input_dir
    if not input_dir.is_dir():
        return None
    pdfs = sorted(input_dir.glob("*.pdf"))
    return pdfs[0].name if pdfs else None


def _to_status_response(job: JobRecord, settings: MeshSettings) -> JobStatusResponse:
    claims_data = _read_json_file_if_present(job.artifacts.claims_path)
    verdicts_data = _read_json_file_if_present(job.artifacts.verdicts_path)
    verdict_counts, primary_verdict = _compute_verdict_summary(verdicts_data)

    repo_data: dict[str, Any] | None = None
    tokens_used = 0
    cost_used = 0.0
    if claims_data is not None:
        raw_repo = claims_data.get("repo")
        if isinstance(raw_repo, dict):
            repo_data = raw_repo
        raw_trace = claims_data.get("extraction_trace")
        if isinstance(raw_trace, dict):
            tokens_val = raw_trace.get("tokens")
            cost_val = raw_trace.get("cost")
            if isinstance(tokens_val, (int, float)) and not isinstance(tokens_val, bool):
                tokens_used = int(tokens_val)
            if isinstance(cost_val, (int, float)) and not isinstance(cost_val, bool):
                cost_used = float(cost_val)

    budget = JobBudgetResponse(
        llm_tokens_used=tokens_used,
        llm_tokens_cap=settings.budgets.max_llm_tokens,
        llm_cost_usd=cost_used,
        llm_cost_cap_usd=settings.api.llm_cost_cap_usd,
        wall_time_cap_s=settings.budgets.max_wall_s,
        max_claims=settings.budgets.max_claims,
        dropped_claims=job.dropped_claims,
    )

    return JobStatusResponse(
        job_id=job.job_id,
        arxiv_url=job.arxiv_url,
        arxiv_id=job.arxiv_id,
        source_kind=job.source_kind,
        file_name=_resolve_input_filename(job),
        repo=repo_data,
        state=job.state,
        failure_reason=job.failure_reason,
        approved=job.approved,
        approved_at=job.approved_at,
        approved_by=job.approved_by,
        selected_claim_ids=job.selected_claim_ids,
        cancelled=job.cancelled,
        dropped_claims=job.dropped_claims,
        primary_verdict=primary_verdict,
        verdict_counts=verdict_counts,
        runner_kind=job.runner_kind or "unknown",
        install_missing_deps=job.install_missing_deps,
        added_dependencies=job.added_dependencies,
        added_versions=job.added_versions,
        budget=budget,
        created_at=job.created_at,
        updated_at=job.updated_at,
        artifact_dir=job.artifact_dir,
        trace=read_trace_events(job.artifacts.trace_path),
    )


def _require_job_or_404(orch: Orchestrator, job_id: str) -> JobRecord:
    job = orch.store.get_job(job_id)
    if job is None:
        raise ApiError(ApiErrorCode.JOB_NOT_FOUND, f"Job not found: {job_id}")
    return job


def _default_error_responses() -> dict[int | str, dict[str, Any]]:
    return {
        400: {"model": ApiErrorResponse},
        403: {"model": ApiErrorResponse},
        404: {"model": ApiErrorResponse},
        409: {"model": ApiErrorResponse},
        413: {"model": ApiErrorResponse},
        422: {"model": ApiErrorResponse},
        429: {"model": ApiErrorResponse},
    }


def _default_runner_availability(runner_kind: str) -> tuple[bool, str | None]:
    if runner_kind != "sandbox":
        return True, None
    try:
        check_docker_available()
        return True, None
    except ConfigError as exc:
        return False, str(exc)


def _recover_interrupted_api_jobs(orch: Orchestrator) -> list[str]:
    """Fail API-owned RUNNING jobs whose OS run lock is unlocked (previous process died).

    Never touches jobs without an 'api:' runner_owner (e.g. CLI runs) or whose lock is held.
    """
    recovered: list[str] = []
    for job in orch.store.list_jobs(state=JobState.RUNNING):
        owner = job.runner_owner or ""
        if not owner.startswith("api:"):
            continue
        lock = JobRunLock(job.artifacts.run_lock_path)
        if not lock.acquire():
            continue
        try:
            fresh = orch.store.get_job(job.job_id)
            if fresh is None or fresh.job_state != JobState.RUNNING:
                continue
            if not (fresh.runner_owner or "").startswith("api:"):
                continue
            orch.store.record_job_runner(job.job_id, runner_owner=None)
            orch.store.transition(
                job.job_id,
                JobState.FAILED,
                detail="Server restarted while job was running.",
                failure_reason=("INTERRUPTED_BY_RESTART: server restarted while job was running"),
            )
            recovered.append(job.job_id)
        except Exception as exc:
            logger.warning("Could not recover interrupted job %s: %s", job.job_id, exc)
        finally:
            lock.release()
    return recovered


class _JobExecutionQueue:
    """Single-worker serialized background executor for approved API jobs."""

    def __init__(self, orch: Orchestrator) -> None:
        self._orch = orch
        self._lock = threading.Lock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._pending: set[str] = set()
        self._active: str | None = None
        self._worker: threading.Thread | None = None
        self._stopping = False

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(
                target=self._run_loop,
                name="mesh-api-job-worker",
                daemon=True,
            )
            self._worker.start()

    def is_queued_or_running(self, job_id: str) -> bool:
        with self._lock:
            return job_id == self._active or job_id in self._pending

    def enqueue(self, job_id: str) -> bool:
        with self._lock:
            if self._stopping or job_id == self._active or job_id in self._pending:
                return False
            self._pending.add(job_id)
            self._ensure_worker()
            self._queue.put(job_id)
            return True

    def wait_idle(self, timeout_s: float = 5.0) -> bool:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            with self._lock:
                if self._active is None and not self._pending:
                    return True
            time.sleep(0.02)
        return False

    def shutdown(self) -> None:
        with self._lock:
            self._stopping = True
            worker = self._worker
            if worker is not None and worker.is_alive():
                self._queue.put(None)
        if worker is not None and worker.is_alive():
            worker.join(timeout=2.0)

    def _execute_one(self, job_id: str) -> None:
        lock = JobRunLock(self._orch.store.require_job(job_id).artifacts.run_lock_path)
        if not lock.acquire():
            logger.info("Skipping job %s: run lock already held by another process.", job_id)
            return
        try:
            owner = f"api:{os.getpid()}"
            job = self._orch.store.get_job(job_id)
            if job is None or job.cancelled or job.job_state != JobState.AWAITING_APPROVAL:
                return
            self._orch.store.record_job_runner(job_id, runner_owner=owner)
            try:
                self._orch.run_job(job_id, execute=True)
            except Exception as exc:
                logger.warning("Background run failed for job %s: %s", job_id, exc)
                return

            fresh = self._orch.store.get_job(job_id)
            if fresh is not None and fresh.job_state == JobState.JUDGED and not fresh.cancelled:
                try:
                    self._orch.report_job(job_id)
                except Exception as exc:
                    logger.warning("Report generation failed for job %s: %s", job_id, exc)
        finally:
            with suppress(Exception):
                self._orch.store.record_job_runner(job_id, runner_owner=None)
            lock.release()

    def _run_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                return
            with self._lock:
                self._pending.discard(item)
                self._active = item
            try:
                self._execute_one(item)
            except Exception as exc:
                logger.warning("Unexpected worker error for job %s: %s", item, exc)
            finally:
                with self._lock:
                    self._active = None
                self._queue.task_done()


def create_app(
    settings: MeshSettings | None = None,
    *,
    orchestrator: Orchestrator | None = None,
) -> FastAPI:
    """Create a FastAPI app wired to the given orchestrator or settings."""
    orch = orchestrator if orchestrator is not None else Orchestrator(settings or load_settings())
    job_queue = _JobExecutionQueue(orch)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        _recover_interrupted_api_jobs(orch)
        yield
        job_queue.shutdown()

    app = FastAPI(title="mesh API", version=API_VERSION, lifespan=lifespan)
    app.state.orchestrator = orch
    app.state.repo_file_http_get = None
    app.state.job_queue = job_queue
    app.state.auto_run_on_approve = True
    app.state.runner_availability_fn = _default_runner_availability

    def _get_runner_status() -> tuple[str, bool, str | None]:
        runner_kind = classify_runner_kind(orch.settings.stages.runner)
        avail_fn: Callable[[str], tuple[bool, str | None]] = app.state.runner_availability_fn
        available, detail = avail_fn(runner_kind)
        return runner_kind, available, detail

    register_exception_handlers(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(orch.settings.api.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    router = APIRouter(prefix=API_PREFIX, responses=_default_error_responses())

    @router.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok", version=API_VERSION)

    @router.get("/config", response_model=ConfigResponse)
    def get_config() -> ConfigResponse:
        max_mb = round(orch.settings.pdf.max_bytes / (1024 * 1024), 4)
        runner_kind, runner_available, runner_detail = _get_runner_status()
        return ConfigResponse(
            execute_enabled=orch.settings.api.execute_enabled,
            upload_enabled=orch.settings.api.upload_enabled,
            max_upload_mb=max_mb,
            retention_days=orch.settings.api.retention_days,
            version=API_VERSION,
            runner_kind=runner_kind,
            runner_available=runner_available,
            runner_detail=runner_detail,
        )

    @router.get("/jobs", response_model=JobListResponse)
    def list_jobs(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        state: str | None = Query(default=None),
        source_kind: str | None = Query(default=None),
    ) -> JobListResponse:
        parsed_state: JobState | None = None
        if state is not None and state.strip():
            try:
                parsed_state = JobState(state.strip().upper())
            except ValueError as exc:
                raise ApiError(
                    ApiErrorCode.BAD_STATE,
                    f"Unknown job state filter: {state!r}",
                    status_code=400,
                ) from exc

        cleaned_source = source_kind.strip() if source_kind and source_kind.strip() else None
        total = orch.store.count_jobs(state=parsed_state, source_kind=cleaned_source)
        records = orch.store.list_jobs(
            state=parsed_state,
            source_kind=cleaned_source,
            limit=limit,
            offset=offset,
        )
        return JobListResponse(
            jobs=[_to_status_response(rec, orch.settings) for rec in records],
            total=total,
            limit=limit,
            offset=offset,
        )

    @router.post("/jobs", response_model=JobStatusResponse, status_code=201)
    def create_job(request: CreateJobRequest) -> JobStatusResponse:
        if request.execute and not orch.settings.api.execute_enabled:
            raise ApiError(
                ApiErrorCode.EXECUTE_DISABLED,
                "Sandbox execution is disabled on this server.",
            )

        try:
            job = orch.create_job(
                request.arxiv_url,
                repo_url=request.repo_url,
                confirm_public=request.confirm_public,
            )
            orch.extract_job(job.job_id)
            if (
                request.execute
                and orch.store.require_job(job.job_id).job_state == JobState.AWAITING_APPROVAL
            ):
                orch.approve_job(job.job_id, approved_by="api-execute")
                orch.run_job(job.job_id, execute=True)
                orch.report_job(job.job_id)
        except Exception as exc:
            raise map_exception_to_api_error(exc) from exc

        updated = orch.store.require_job(job.job_id)
        return _to_status_response(updated, orch.settings)

    @router.post("/jobs/upload", response_model=JobStatusResponse, status_code=201)
    async def upload_job(
        file: UploadFile = File(...),  # noqa: B008
        arxiv_url: str | None = Form(default=None),
        arxiv_id: str | None = Form(default=None),
        repo_url: str | None = Form(default=None),
        confirm_public: bool = Form(default=False),
        execute: bool = Form(default=False),
    ) -> JobStatusResponse:
        if not orch.settings.api.upload_enabled:
            raise ApiError(
                ApiErrorCode.UPLOAD_DISABLED,
                "PDF uploads are disabled on this server.",
            )
        if execute and not orch.settings.api.execute_enabled:
            raise ApiError(
                ApiErrorCode.EXECUTE_DISABLED,
                "Sandbox execution is disabled on this server.",
            )
        if arxiv_url is not None and arxiv_url.strip():
            raise ApiError(
                ApiErrorCode.INVALID_URL,
                "Provide exactly one input: either an arXiv URL or a PDF file, not both.",
            )

        max_bytes = orch.settings.pdf.max_bytes
        data = await file.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ApiError(
                ApiErrorCode.FILE_TOO_LARGE,
                f"PDF file exceeds maximum allowed size (> {max_bytes} bytes).",
            )

        try:
            job, _ = orch.create_job_from_pdf(
                data,
                filename=file.filename or "paper.pdf",
                arxiv_id_override=arxiv_id,
                repo_url=repo_url,
                confirm_public=confirm_public,
            )
            orch.extract_job(job.job_id)
            if (
                execute
                and orch.store.require_job(job.job_id).job_state == JobState.AWAITING_APPROVAL
            ):
                orch.approve_job(job.job_id, approved_by="api-execute")
                orch.run_job(job.job_id, execute=True)
                orch.report_job(job.job_id)
        except Exception as exc:
            raise map_exception_to_api_error(exc) from exc

        updated = orch.store.require_job(job.job_id)
        return _to_status_response(updated, orch.settings)

    @router.get("/jobs/{job_id}", response_model=JobStatusResponse)
    def get_job(job_id: str) -> JobStatusResponse:
        job = _require_job_or_404(orch, job_id)
        return _to_status_response(job, orch.settings)

    @router.get("/jobs/{job_id}/claims")
    def get_job_claims(job_id: str) -> dict[str, Any]:
        job = _require_job_or_404(orch, job_id)
        claims_data = _read_json_file_if_present(job.artifacts.claims_path)
        if claims_data is None:
            raise ApiError(
                ApiErrorCode.BAD_STATE,
                f"Claims not available yet for job {job_id} (state={job.state})",
            )
        return claims_data

    @router.get("/jobs/{job_id}/verdicts")
    def get_job_verdicts(job_id: str) -> dict[str, Any]:
        job = _require_job_or_404(orch, job_id)
        verdicts_data = _read_json_file_if_present(job.artifacts.verdicts_path)
        if verdicts_data is None:
            raise ApiError(
                ApiErrorCode.BAD_STATE,
                f"Verdicts not available yet for job {job_id} (state={job.state})",
            )
        overlay_verdicts: list[dict[str, Any]] = []
        for rec in sorted(orch.store.list_overlays(job_id), key=lambda o: o.overlay_id):
            if not rec.verdict_path:
                continue
            ov_path = Path(rec.verdict_path)
            ov_data = _read_json_file_if_present(ov_path)
            if ov_data is None:
                continue
            overlay_verdicts.append(
                {
                    "overlay_id": rec.overlay_id,
                    "claim_id": rec.claim_id,
                    "state": rec.state,
                    "verdict_path": rec.verdict_path,
                    "runner_kind": rec.runner_kind or "unknown",
                    "verdict": ov_data,
                }
            )
        payload = dict(verdicts_data)
        payload["runner_kind"] = job.runner_kind or "unknown"
        payload["install_missing_deps"] = job.install_missing_deps
        payload["added_dependencies"] = job.added_dependencies
        payload["added_versions"] = job.added_versions
        payload["overlay_verdicts"] = overlay_verdicts
        return payload

    @router.get("/jobs/{job_id}/missing-deps", response_model=MissingDepsResponse)
    def get_job_missing_deps(job_id: str) -> MissingDepsResponse:
        job = _require_job_or_404(orch, job_id)
        if not job.artifacts.claims_path.is_file():
            raise ApiError(
                ApiErrorCode.BAD_STATE,
                f"Claims not available yet for job {job_id} (state={job.state})",
            )
        claims_file = ClaimsFile.model_validate_json(
            job.artifacts.claims_path.read_text(encoding="utf-8")
        )
        checkout_dir = (
            job.artifacts.repo_checkout_dir if job.artifacts.repo_checkout_dir.is_dir() else None
        )
        report = inspect_job_missing_deps(
            claims_file.repo,
            claims_file.claims,
            checkout_dir=checkout_dir,
            max_bytes=orch.settings.api.max_repo_file_bytes,
        )
        data = report.to_dict()
        return MissingDepsResponse(job_id=job_id, **data)  # type: ignore[arg-type]

    @router.get("/jobs/{job_id}/source/pdf")
    def get_job_source_pdf(job_id: str) -> FileResponse:
        job = _require_job_or_404(orch, job_id)
        input_dir = job.artifacts.input_dir
        pdfs = sorted(input_dir.glob("*.pdf")) if input_dir.is_dir() else []
        if not pdfs:
            raise ApiError(
                "NOT_FOUND",
                f"No stored PDF available for job {job_id}.",
                status_code=404,
            )
        pdf_path = pdfs[0]
        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{pdf_path.name}"'},
        )

    @router.get("/jobs/{job_id}/source/tables", response_model=SourceTablesResponse)
    def get_job_source_tables(job_id: str) -> SourceTablesResponse:
        job = _require_job_or_404(orch, job_id)
        claims_data = _read_json_file_if_present(job.artifacts.claims_path)
        if claims_data is None:
            raise ApiError(
                ApiErrorCode.BAD_STATE,
                f"Source tables not available yet for job {job_id} (state={job.state})",
            )
        tables = build_source_tables(job.artifacts.source_tables_path, claims_data)
        return SourceTablesResponse(
            job_id=job_id,
            tables=[SourceTableGridResponse.model_validate(t) for t in tables],
        )

    @router.get("/jobs/{job_id}/repo/file", response_model=RepoFilePreviewResponse)
    def get_job_repo_file(
        job_id: str,
        path: str = Query(..., min_length=1),
    ) -> RepoFilePreviewResponse:
        job = _require_job_or_404(orch, job_id)
        try:
            validate_repo_relative_path(path)
        except InvalidRepoPathError as exc:
            raise ApiError("INVALID_PATH", str(exc), status_code=400) from exc

        claims_data = _read_json_file_if_present(job.artifacts.claims_path)
        if claims_data is None:
            raise ApiError(
                ApiErrorCode.BAD_STATE,
                f"Repository info not available yet for job {job_id} (state={job.state})",
            )
        repo_data = claims_data.get("repo")
        if not isinstance(repo_data, dict) or not repo_data.get("url"):
            raise ApiError(
                ApiErrorCode.NO_REPO,
                f"Job {job_id} has no associated public repository.",
            )

        try:
            if job.artifacts.repo_checkout_dir.is_dir():
                rel_posix, content, truncated = read_repo_file_preview(
                    job.artifacts.repo_checkout_dir,
                    path,
                    max_bytes=orch.settings.api.max_repo_file_bytes,
                )
            else:
                rel_posix, content, truncated = fetch_github_repo_file_preview(
                    str(repo_data.get("url", "")),
                    str(repo_data.get("commit", "")),
                    path,
                    max_bytes=orch.settings.api.max_repo_file_bytes,
                    http_get=app.state.repo_file_http_get,
                )
        except InvalidRepoPathError as exc:
            raise ApiError("INVALID_PATH", str(exc), status_code=400) from exc
        except InvalidCommitShaError as exc:
            raise ApiError("INVALID_COMMIT", str(exc), status_code=400) from exc
        except BinaryRepoFileError as exc:
            raise ApiError("BINARY_FILE", str(exc), status_code=415) from exc
        except FileNotFoundError as exc:
            raise ApiError("FILE_NOT_FOUND", str(exc), status_code=404) from exc
        except RepoPreviewRateLimitError as exc:
            raise ApiError(ApiErrorCode.RATE_LIMITED, str(exc), status_code=429) from exc
        except RepoPreviewFetchError as exc:
            raise ApiError("UPSTREAM_ERROR", str(exc), status_code=502) from exc
        except Exception as exc:
            raise map_exception_to_api_error(exc) from exc

        return RepoFilePreviewResponse(
            job_id=job_id,
            path=rel_posix,
            commit=str(repo_data.get("commit", "")),
            repo_url=str(repo_data.get("url", "")),
            content=content,
            truncated=truncated,
        )

    @router.post("/jobs/{job_id}/approve", response_model=JobStatusResponse)
    def approve_job_endpoint(job_id: str, request: ApproveJobRequest) -> JobStatusResponse:
        _require_job_or_404(orch, job_id)
        if not orch.settings.api.execute_enabled:
            raise ApiError(
                ApiErrorCode.EXECUTE_DISABLED,
                "Sandbox execution is disabled on this server.",
            )
        selected = [cid.strip() for cid in request.selected_claim_ids if cid.strip()]
        if not selected:
            raise ApiError(
                ApiErrorCode.NO_CLAIMS_SELECTED,
                "Select at least one claim before approving sandbox execution.",
            )
        runner_kind, runner_available, runner_detail = _get_runner_status()
        if runner_kind == "sandbox" and not runner_available:
            raise ApiError(
                "RUNNER_UNAVAILABLE",
                runner_detail or "Sandbox runner is unavailable.",
                status_code=503,
            )
        if job_queue.is_queued_or_running(job_id):
            raise ApiError(
                ApiErrorCode.BAD_STATE,
                f"Job {job_id} is already queued or running.",
            )
        try:
            updated = orch.approve_job(
                job_id,
                approved_by=request.approved_by.strip() or "api",
                selected_claim_ids=selected,
                install_missing_deps=request.install_missing_deps,
            )
        except ValueError as exc:
            raise ApiError("INVALID_CLAIM_ID", str(exc), status_code=400) from exc
        except Exception as exc:
            raise map_exception_to_api_error(exc) from exc

        if app.state.auto_run_on_approve:
            enqueued = job_queue.enqueue(job_id)
            if not enqueued:
                raise ApiError(
                    ApiErrorCode.BAD_STATE,
                    f"Job {job_id} is already queued or running.",
                )
        return _to_status_response(updated, orch.settings)

    @router.post("/jobs/{job_id}/cancel", response_model=JobStatusResponse)
    def cancel_job_endpoint(job_id: str) -> JobStatusResponse:
        _require_job_or_404(orch, job_id)
        try:
            updated = orch.cancel_job(job_id)
        except Exception as exc:
            raise map_exception_to_api_error(exc) from exc
        return _to_status_response(updated, orch.settings)

    @router.get("/jobs/{job_id}/events", response_model=JobEventsResponse)
    def get_job_events(
        job_id: str,
        since_seq: int | None = Query(default=None, ge=0),
    ) -> JobEventsResponse:
        job = _require_job_or_404(orch, job_id)
        events = read_run_events(job.artifacts.events_path, since_seq=since_seq)
        return JobEventsResponse(job_id=job_id, since_seq=since_seq, events=events)

    @router.get("/jobs/{job_id}/events/stream")
    async def stream_job_events(
        job_id: str,
        request: Request,
        since_seq: int | None = Query(default=None, ge=0),
        follow: bool = Query(default=False),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        job = _require_job_or_404(orch, job_id)

        cursor = since_seq
        if last_event_id is not None and last_event_id.strip():
            try:
                parsed_last = int(last_event_id.strip())
            except ValueError as exc:
                raise ApiError(
                    "BAD_REQUEST",
                    f"Invalid Last-Event-ID header: {last_event_id!r}",
                    status_code=400,
                ) from exc
            if parsed_last < 0:
                raise ApiError(
                    "BAD_REQUEST",
                    "Last-Event-ID header must be non-negative.",
                    status_code=400,
                )
            cursor = parsed_last

        terminal_states = {JobState.REPORTED.value, JobState.FAILED.value, JobState.CANCELLED.value}

        async def _event_generator() -> Any:
            current_cursor = cursor
            polls = 0
            while True:
                events = read_run_events(job.artifacts.events_path, since_seq=current_cursor)
                for event in events:
                    seq = event.get("seq")
                    if isinstance(seq, int):
                        current_cursor = seq
                    ev_type = str(event.get("type", "message"))
                    data_json = json.dumps(event, sort_keys=True)
                    yield f"id: {seq}\nevent: {ev_type}\ndata: {data_json}\n\n"

                if not follow:
                    break
                if await request.is_disconnected():
                    break
                latest = orch.store.get_job(job_id)
                if latest is None or latest.state in terminal_states:
                    break
                polls += 1
                if polls >= 60:
                    break
                await asyncio.sleep(0.25)

        return StreamingResponse(
            _event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/benchmark", response_model=BenchmarkResponse)
    def get_benchmark() -> BenchmarkResponse:
        report_path = (
            orch.settings.api.benchmark_report_path
            if orch.settings.api.benchmark_report_path is not None
            else orch.settings.runs_dir / "eval" / EVAL_REPORT_FILENAME
        )
        payload = load_benchmark_response(report_path)
        return BenchmarkResponse.model_validate(payload)

    @router.get("/jobs/{job_id}/report")
    def get_report(
        job_id: str,
        report_format: Literal["md", "html"] = Query(default="md", alias="format"),
    ) -> PlainTextResponse:
        job = _require_job_or_404(orch, job_id)
        report_path = (
            job.artifacts.report_md_path
            if report_format == "md"
            else job.artifacts.report_html_path
        )
        if not report_path.is_file():
            raise ApiError(
                ApiErrorCode.BAD_STATE,
                (
                    f"Report ({report_format}) not available yet for job {job_id} "
                    f"(state={job.state})"
                ),
            )
        media_type = "text/markdown" if report_format == "md" else "text/html"
        return PlainTextResponse(
            content=report_path.read_text(encoding="utf-8"),
            media_type=media_type,
        )

    @router.post(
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
            raise ApiError(
                "INVALID_OVERLAY",
                "Overlay YAML must be valid UTF-8.",
                status_code=400,
            ) from exc

        try:
            record = orch.submit_overlay(job_id, raw_yaml, actor="api")
        except Exception as exc:
            raise map_exception_to_api_error(exc) from exc

        return _to_overlay_response(record)

    @router.get("/jobs/{job_id}/overlays", response_model=JobOverlaysResponse)
    def list_overlays_endpoint(job_id: str) -> JobOverlaysResponse:
        job = _require_job_or_404(orch, job_id)
        overlays = [_to_overlay_response(rec) for rec in orch.store.list_overlays(job_id)]
        events = read_status_events(job.artifacts.status_log_path)
        return JobOverlaysResponse(job_id=job_id, overlays=overlays, status_log=events)

    @router.post("/overlays/{overlay_id}/approve", response_model=OverlayStatusResponse)
    async def approve_overlay_endpoint(
        overlay_id: str,
        request: Request,
    ) -> OverlayStatusResponse:
        _require_yaml_content_type(request, allow_empty=True)
        runner_kind, runner_available, runner_detail = _get_runner_status()
        if runner_kind == "sandbox" and not runner_available:
            raise ApiError(
                "RUNNER_UNAVAILABLE",
                runner_detail or "Sandbox runner is unavailable.",
                status_code=503,
            )
        data = _parse_optional_decision_yaml(await request.body())
        actor = data.get("actor", "api-maintainer")
        try:
            record, _ = orch.approve_overlay(overlay_id, actor=actor)
        except KeyError as exc:
            raise ApiError("OVERLAY_NOT_FOUND", str(exc).strip("'\""), status_code=404) from exc
        except Exception as exc:
            raise map_exception_to_api_error(exc) from exc
        return _to_overlay_response(record)

    @router.post("/overlays/{overlay_id}/reject", response_model=OverlayStatusResponse)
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
            raise ApiError("OVERLAY_NOT_FOUND", str(exc).strip("'\""), status_code=404) from exc
        except Exception as exc:
            raise map_exception_to_api_error(exc) from exc
        return _to_overlay_response(record)

    app.include_router(router)
    return app


app = create_app()
