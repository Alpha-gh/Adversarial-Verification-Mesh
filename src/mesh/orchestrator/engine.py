"""Core orchestrator engine: lifecycle, budgets, approval gate, resume, and worker loop."""

from __future__ import annotations

import platform
import shlex
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mesh.contracts import (
    Claim,
    ClaimExtractor,
    ClaimRunner,
    ClaimsFile,
    EnvSnapshot,
    Reporter,
    SkippedItem,
    Verdict,
    VerdictKind,
    VerdictsFile,
)
from mesh.orchestrator.guard import extract_arxiv_id, validate_arxiv_url
from mesh.orchestrator.pdf_intake import (
    PdfIntakeResult,
    load_pdf_bytes_from_path,
    store_pdf_input,
    validate_and_inspect_pdf,
)
from mesh.orchestrator.settings import MeshSettings, load_stage
from mesh.orchestrator.states import (
    JobState,
    append_trace_event,
    read_trace_events,
    utc_now_iso,
)
from mesh.orchestrator.store import JobRecord, JobStore
from mesh.reporter import format_source_line, inject_source_header

JUDGE_VERSION = "0.1.0"


class ApprovalRequiredError(RuntimeError):
    """Raised when attempting to execute a job without --execute and recorded approval."""


class BudgetExceededError(RuntimeError):
    """Raised when a job exceeds a configured budget limit."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def skipped_to_verdict(item: SkippedItem, index: int, arxiv_id: str) -> Verdict:
    """Convert a Stage 1 SkippedItem into an UNVERIFIABLE_NO_ARTIFACTS Verdict."""
    return Verdict(
        schema_version="1.0",
        claim_id=f"arxiv:{arxiv_id}#skipped.{index}",
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=item.reason_code,
        reported=None,
        measured_runs=[],
        measured_agg=None,
        delta=None,
        tolerance_applied=None,
        commands_run=[],
        runs=[],
        env=EnvSnapshot(
            image_digest="none",
            python=platform.python_version(),
            packages={},
            commit="none",
        ),
        seed=None,
        traceback=None,
        judge_version=JUDGE_VERSION,
    )


def format_approval_summary(claims_file: ClaimsFile) -> str:
    """Format extracted claims and exact commands for human review at AWAITING_APPROVAL."""
    lines: list[str] = [
        f"Paper: {claims_file.paper.arxiv_id} - {claims_file.paper.title}",
        f"Claims pending execution ({len(claims_file.claims)}):",
    ]
    for idx, claim in enumerate(claims_file.claims, start=1):
        cmd = " ".join(shlex.quote(arg) for arg in claim.entry.argv)
        lines.append(
            f"  {idx}. {claim.claim_id} | {claim.dataset} / {claim.metric} = {claim.reported}"
        )
        lines.append(
            f"     command: {cmd} (cwd={claim.entry.cwd}, timeout={claim.entry.timeout_s}s)"
        )
    if claims_file.skipped:
        lines.append(f"Skipped items ({len(claims_file.skipped)}):")
        for item in claims_file.skipped:
            lines.append(f"  - [{item.reason_code.value}] {item.hint}")
    return "\n".join(lines)


class Orchestrator:
    """Drives mesh jobs through the persisted state machine with configurable stages."""

    def __init__(
        self,
        settings: MeshSettings,
        *,
        store: JobStore | None = None,
        extractor: ClaimExtractor | None = None,
        runner: ClaimRunner | None = None,
        reporter: Reporter | None = None,
    ) -> None:
        self.settings = settings
        self.store = store if store is not None else JobStore(settings.resolved_db_path)
        self._extractor = extractor
        self._runner = runner
        self._reporter = reporter

    @property
    def extractor(self) -> ClaimExtractor:
        if self._extractor is None:
            self._extractor = load_stage(self.settings.stages.extractor, ClaimExtractor)  # type: ignore[type-abstract]
        return self._extractor

    @property
    def runner(self) -> ClaimRunner:
        if self._runner is None:
            self._runner = load_stage(self.settings.stages.runner, ClaimRunner)  # type: ignore[type-abstract]
        return self._runner

    @property
    def reporter(self) -> Reporter:
        if self._reporter is None:
            self._reporter = load_stage(self.settings.stages.reporter, Reporter)  # type: ignore[type-abstract]
        return self._reporter

    def _fail(self, job_id: str, reason: str, detail: str) -> None:
        self.store.transition(job_id, JobState.FAILED, detail=detail, failure_reason=reason)

    def _check_wall_budget(self, job_id: str, start_monotonic: float) -> None:
        elapsed = time.monotonic() - start_monotonic
        limit = self.settings.budgets.max_wall_s
        if elapsed > limit:
            msg = f"Wall-clock budget exceeded: {elapsed:.3f}s > {limit:.3f}s"
            self._fail(job_id, "MAX_WALL_TIME_EXCEEDED", msg)
            raise BudgetExceededError("MAX_WALL_TIME_EXCEEDED", msg)

    def create_job(self, arxiv_url: str, *, job_id: str | None = None) -> JobRecord:
        """Validate the arXiv URL before creating a QUEUED job and artifact layout."""
        canonical_url = validate_arxiv_url(arxiv_url)
        arxiv_id = extract_arxiv_id(canonical_url)
        return self.store.create_job(
            arxiv_url=canonical_url,
            arxiv_id=arxiv_id,
            runs_dir=self.settings.runs_dir,
            job_id=job_id,
        )

    def create_job_from_pdf(
        self,
        source: Path | bytes,
        *,
        filename: str | None = None,
        arxiv_id_override: str | None = None,
        job_id: str | None = None,
    ) -> tuple[JobRecord, PdfIntakeResult]:
        """Validate an uploaded arXiv PDF, persist it under input/, and queue the job."""
        if isinstance(source, Path):
            data = load_pdf_bytes_from_path(source, max_bytes=self.settings.pdf.max_bytes)
            resolved_name = filename or source.name
        else:
            data = source
            resolved_name = filename or "paper.pdf"

        intake = validate_and_inspect_pdf(
            data,
            filename=resolved_name,
            pdf_settings=self.settings.pdf,
            arxiv_id_override=arxiv_id_override,
        )
        job = self.store.create_job(
            arxiv_url=intake.canonical_url,
            arxiv_id=intake.arxiv_id,
            runs_dir=self.settings.runs_dir,
            job_id=job_id,
        )
        stored_path = store_pdf_input(
            data,
            filename=intake.filename,
            input_dir=job.artifacts.input_dir,
        )
        append_trace_event(
            job.artifacts.trace_path,
            from_state=JobState.QUEUED,
            to_state=JobState.QUEUED,
            detail=(
                f"stored input PDF {stored_path.name} "
                f"(sha256={intake.sha256}, size_bytes={intake.size_bytes}, "
                f"pages={intake.page_count}, id_source={intake.source})"
            ),
        )
        return job, intake

    def extract_job(self, job_id: str) -> ClaimsFile:
        """Run Stage 1 extraction, enforce budgets, persist claims.json, and pause."""
        job = self.store.require_job(job_id)
        current = job.job_state
        if current == JobState.QUEUED:
            job = self.store.transition(job_id, JobState.EXTRACTING, detail="starting extraction")
        elif current == JobState.EXTRACTING:
            append_trace_event(
                job.artifacts.trace_path,
                from_state=JobState.EXTRACTING,
                to_state=JobState.EXTRACTING,
                detail="resuming extraction",
            )
        else:
            msg = f"Cannot extract job {job_id} in state {current.value}"
            raise RuntimeError(msg)

        started = time.monotonic()
        try:
            claims_file = self.extractor.extract(job.arxiv_url)
        except Exception as exc:
            self._fail(job_id, "EXTRACTION_ERROR", str(exc))
            raise

        self._check_wall_budget(job_id, started)

        tokens = claims_file.extraction_trace.tokens
        token_limit = self.settings.budgets.max_llm_tokens
        if tokens > token_limit:
            msg = f"LLM token budget exceeded: {tokens} > {token_limit}"
            self._fail(job_id, "MAX_LLM_TOKENS_EXCEEDED", msg)
            raise BudgetExceededError("MAX_LLM_TOKENS_EXCEEDED", msg)

        max_claims = self.settings.budgets.max_claims
        if len(claims_file.claims) > max_claims:
            kept: list[Claim] = claims_file.claims[:max_claims]
            dropped = claims_file.claims[max_claims:]
            dropped_ids = ", ".join(c.claim_id for c in dropped)
            claims_file = claims_file.model_copy(update={"claims": kept})
            self.store.record_dropped_claims(job_id, len(dropped))
            append_trace_event(
                job.artifacts.trace_path,
                from_state=JobState.EXTRACTING,
                to_state=JobState.EXTRACTING,
                detail=(
                    f"dropped {len(dropped)} claim(s) over max_claims={max_claims}: {dropped_ids}"
                ),
            )

        job.artifacts.ensure_dirs()
        job.artifacts.claims_path.write_text(
            claims_file.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
        )
        self.store.transition(
            job_id,
            JobState.AWAITING_APPROVAL,
            detail=(
                f"extracted {len(claims_file.claims)} claim(s), {len(claims_file.skipped)} skipped"
            ),
        )
        return claims_file

    def approve_job(self, job_id: str, *, approved_by: str = "cli") -> JobRecord:
        """Record explicit execution approval on an AWAITING_APPROVAL job."""
        return self.store.record_approval(job_id, approved_by=approved_by)

    def run_job(self, job_id: str, *, execute: bool = False) -> VerdictsFile:
        """Execute Stage 2 (or resume if already RUNNING) and persist verdicts.json."""
        job = self.store.require_job(job_id)
        current = job.job_state

        if current == JobState.AWAITING_APPROVAL:
            if not execute:
                msg = (
                    f"Job {job_id} is AWAITING_APPROVAL. "
                    "Pass --execute with explicit recorded approval to run."
                )
                raise ApprovalRequiredError(msg)
            if not job.approved:
                msg = (
                    f"Job {job_id} has no recorded approval. "
                    "Record approval explicitly before running."
                )
                raise ApprovalRequiredError(msg)
            job = self.store.transition(job_id, JobState.RUNNING, detail="starting execution")
        elif current == JobState.RUNNING:
            if not execute:
                msg = f"Job {job_id} is RUNNING; pass --execute to resume."
                raise ApprovalRequiredError(msg)
            if not job.approved:
                msg = f"Job {job_id} has no recorded approval."
                raise ApprovalRequiredError(msg)
            append_trace_event(
                job.artifacts.trace_path,
                from_state=JobState.RUNNING,
                to_state=JobState.RUNNING,
                detail="resuming execution from persisted claims.json",
            )
        else:
            msg = f"Cannot run job {job_id} in state {current.value}"
            raise RuntimeError(msg)

        if not job.artifacts.claims_path.is_file():
            msg = f"Missing claims.json for job {job_id}"
            self._fail(job_id, "MISSING_CLAIMS_FILE", msg)
            raise FileNotFoundError(msg)

        claims_file = ClaimsFile.model_validate_json(
            job.artifacts.claims_path.read_text(encoding="utf-8")
        )

        started = time.monotonic()
        verdicts: list[Verdict] = []
        try:
            for claim in claims_file.claims:
                self._check_wall_budget(job_id, started)
                verdicts.append(self.runner.run(claim, self.settings.run_config))
                self._check_wall_budget(job_id, started)
        except BudgetExceededError:
            raise
        except Exception as exc:
            self._fail(job_id, "RUNNER_ERROR", str(exc))
            raise

        verdicts.extend(
            skipped_to_verdict(item, index=idx, arxiv_id=claims_file.paper.arxiv_id)
            for idx, item in enumerate(claims_file.skipped)
        )

        verdicts_file = VerdictsFile(
            schema_version="1.0",
            job_id=job_id,
            arxiv_id=claims_file.paper.arxiv_id,
            created_at=utc_now_iso(),
            verdicts=verdicts,
        )
        job.artifacts.ensure_dirs()
        job.artifacts.verdicts_path.write_text(
            verdicts_file.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
        )
        self.store.transition(
            job_id,
            JobState.JUDGED,
            detail=f"recorded {len(verdicts)} verdict(s)",
        )
        return verdicts_file

    def report_job(self, job_id: str) -> dict[str, Path]:
        """Render Stage 3 report artifacts and transition JUDGED -> REPORTED."""
        job = self.store.require_job(job_id)
        if job.job_state != JobState.JUDGED:
            msg = f"Cannot report job {job_id} in state {job.job_state.value}; expected JUDGED"
            raise RuntimeError(msg)

        claims_file = ClaimsFile.model_validate_json(
            job.artifacts.claims_path.read_text(encoding="utf-8")
        )
        verdicts_file = VerdictsFile.model_validate_json(
            job.artifacts.verdicts_path.read_text(encoding="utf-8")
        )

        try:
            rendered = self.reporter.render(claims_file, verdicts_file)
        except Exception as exc:
            self._fail(job_id, "REPORTER_ERROR", str(exc))
            raise

        source_line = format_source_line(
            arxiv_url=job.arxiv_url,
            arxiv_id=job.arxiv_id,
            trace_events=read_trace_events(job.artifacts.trace_path),
        )
        rendered = inject_source_header(rendered, source_line)

        written: dict[str, Path] = {}
        for filename, content in rendered.items():
            out_path = job.artifacts.root / filename
            out_path.write_text(content, encoding="utf-8")
            written[filename] = out_path

        self.store.transition(
            job_id,
            JobState.REPORTED,
            detail=f"wrote report artifacts: {', '.join(sorted(written))}",
        )
        return written

    def resume_job(self, job_id: str, *, execute: bool = False) -> JobRecord:
        """Resume a job from its last persisted state without repeating finished stages."""
        job = self.store.require_job(job_id)
        state = job.job_state

        if state in {JobState.QUEUED, JobState.EXTRACTING}:
            self.extract_job(job_id)
            job = self.store.require_job(job_id)
            if not execute or not job.approved:
                return job

        job = self.store.require_job(job_id)
        if job.job_state == JobState.AWAITING_APPROVAL:
            if not execute or not job.approved:
                return job
            self.run_job(job_id, execute=True)
        elif job.job_state == JobState.RUNNING:
            if not execute:
                return job
            self.run_job(job_id, execute=True)

        job = self.store.require_job(job_id)
        if job.job_state == JobState.JUDGED:
            self.report_job(job_id)

        return self.store.require_job(job_id)

    def run_batch(self, job_ids: list[str], *, execute: bool = False) -> list[JobRecord]:
        """Process multiple jobs through a worker pool bounded by max_concurrency."""
        max_workers = self.settings.worker.max_concurrency
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(self.resume_job, jid, execute=execute) for jid in job_ids]
            return [future.result() for future in futures]
