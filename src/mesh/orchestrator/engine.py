"""Core orchestrator engine: lifecycle, budgets, approval gate, resume, and worker loop."""

from __future__ import annotations

import inspect
import json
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
    PdfClaimExtractor,
    RepoRef,
    Reporter,
    SkippedItem,
    Verdict,
    VerdictKind,
    VerdictsFile,
)
from mesh.orchestrator.dep_inspector import (
    inspect_job_missing_deps,
    normalize_dist_name,
    package_name_from_spec,
)
from mesh.orchestrator.events import JsonlRunEventSink, read_run_events
from mesh.orchestrator.guard import (
    extract_arxiv_id,
    validate_arxiv_url,
    validate_github_repo_url,
)
from mesh.orchestrator.overlays import (
    OVERLAY_VERDICT_FILENAME,
    OverlayState,
    OverlayValidationError,
    append_status_event,
    compute_overlay_hash,
    parse_overlay_yaml,
    resolve_input_source_id,
)
from mesh.orchestrator.pdf_intake import (
    PdfIntakeResult,
    load_pdf_bytes_from_path,
    store_pdf_input,
    validate_and_inspect_pdf,
)
from mesh.orchestrator.settings import (
    REAL_RUNNER_SPEC,
    MeshSettings,
    check_docker_available,
    classify_runner_kind,
    load_stage,
    resolve_runner_spec,
)
from mesh.orchestrator.states import (
    JobState,
    append_trace_event,
    read_trace_events,
    redact_secrets,
    utc_now_iso,
)
from mesh.orchestrator.store import JobRecord, JobStore, OverlayRecord
from mesh.reporter import (
    TEXT_STATEMENTS_FILENAME,
    format_source_line,
    inject_added_deps_header,
    inject_history_section,
    inject_source_header,
    inject_text_statements_from_file,
)

JUDGE_VERSION = "0.1.0"
ERROR_CODE_RUNNER_NOT_CONFIGURED = "RUNNER_NOT_CONFIGURED"


def _is_runner_not_configured_error(exc: Exception) -> bool:
    return any(cls.__name__ == "RunnerNotConfiguredError" for cls in type(exc).__mro__)


def _configure_accepts_added_deps(configure_fn: object) -> bool:
    try:
        sig = inspect.signature(configure_fn)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == "added_dependencies" and param.kind in {
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        }:
            return True
    return False


def _maybe_configure_runner(
    runner: ClaimRunner,
    repo: RepoRef | None,
    job_id: str,
    runs_root: Path,
    *,
    added_dependencies: list[str] | None = None,
) -> None:
    configure = getattr(runner, "configure_job", None)
    if callable(configure):
        if added_dependencies and _configure_accepts_added_deps(configure):
            configure(repo, job_id, runs_root, added_dependencies=added_dependencies)
        else:
            configure(repo, job_id, runs_root)


def _emit_job_failed_event(job: JobRecord, *, error_code: str, detail: str) -> None:
    existing = read_run_events(job.artifacts.events_path)
    next_seq = (
        max((int(e["seq"]) for e in existing if isinstance(e.get("seq"), int)), default=0) + 1
    )
    sink = JsonlRunEventSink(job.artifacts.events_path)
    sink.emit(
        {
            "seq": next_seq,
            "ts": utc_now_iso(),
            "type": "job_failed",
            "claim_id": None,
            "payload": {
                "error_code": error_code,
                "detail": redact_secrets(detail),
            },
        }
    )


class ApprovalRequiredError(RuntimeError):
    """Raised when attempting to execute a job without --execute and recorded approval."""


class PublicConfirmationRequiredError(ValueError):
    """Raised when a non-arXiv PDF is submitted without explicit --confirm-public."""


class BudgetExceededError(RuntimeError):
    """Raised when a job exceeds a configured budget limit."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def skipped_to_verdict(
    item: SkippedItem,
    index: int,
    arxiv_id: str | None,
    *,
    paper_prefix: str | None = None,
) -> Verdict:
    """Convert a Stage 1 SkippedItem into an UNVERIFIABLE_NO_ARTIFACTS Verdict."""
    resolved_prefix = paper_prefix if paper_prefix is not None else f"arxiv:{arxiv_id}"
    return Verdict(
        schema_version="1.0",
        claim_id=f"{resolved_prefix}#skipped.{index}",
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
            resolved_spec = resolve_runner_spec(self.settings.stages.runner)
            if resolved_spec == REAL_RUNNER_SPEC:
                check_docker_available()
            self._runner = load_stage(resolved_spec, ClaimRunner)  # type: ignore[type-abstract]
        return self._runner

    def build_runner_for_job(self, job: JobRecord) -> ClaimRunner:
        """Build a per-job runner, injecting JsonlRunEventSink when supported."""
        if self._runner is not None:
            return self._runner
        resolved_spec = resolve_runner_spec(self.settings.stages.runner)
        if resolved_spec == REAL_RUNNER_SPEC:
            check_docker_available()
        sink = JsonlRunEventSink(job.artifacts.events_path)
        return load_stage(resolved_spec, ClaimRunner, event_sink=sink)  # type: ignore[type-abstract]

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

    def create_job(
        self,
        arxiv_url: str,
        *,
        job_id: str | None = None,
        repo_url: str | None = None,
        confirm_public: bool = False,
    ) -> JobRecord:
        """Validate the arXiv URL (and optional repo URL) before creating a QUEUED job."""
        canonical_url = validate_arxiv_url(arxiv_url)
        validated_repo_url = validate_github_repo_url(repo_url) if repo_url is not None else None
        arxiv_id = extract_arxiv_id(canonical_url)
        return self.store.create_job(
            arxiv_url=canonical_url,
            arxiv_id=arxiv_id,
            runs_dir=self.settings.runs_dir,
            job_id=job_id,
            repo_url=validated_repo_url,
            confirm_public=confirm_public,
        )

    def create_job_from_pdf(
        self,
        source: Path | bytes,
        *,
        filename: str | None = None,
        arxiv_id_override: str | None = None,
        repo_url: str | None = None,
        confirm_public: bool = False,
        job_id: str | None = None,
    ) -> tuple[JobRecord, PdfIntakeResult]:
        """Validate an uploaded PDF, persist it under input/, and queue the job."""
        validated_repo_url = validate_github_repo_url(repo_url) if repo_url is not None else None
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
            allow_non_arxiv=True,
        )
        if intake.source_kind == "pdf_upload" and not confirm_public:
            msg = (
                "No arXiv identifier stamp found on page 1. To process a non-arXiv PDF, "
                "pass --confirm-public to confirm you may share this paper's text with the LLM "
                "(or pass --arxiv-id <id> if this is an arXiv paper without a standard stamp)."
            )
            raise PublicConfirmationRequiredError(msg)

        stored_arxiv_id = (
            intake.arxiv_id if intake.arxiv_id is not None else f"pdf:{intake.sha256[:12]}"
        )
        job = self.store.create_job(
            arxiv_url=intake.canonical_url,
            arxiv_id=stored_arxiv_id,
            runs_dir=self.settings.runs_dir,
            job_id=job_id,
            source_kind=intake.source_kind,
            source_sha256=intake.sha256,
            repo_url=validated_repo_url,
            confirm_public=confirm_public,
        )
        stored_path = store_pdf_input(
            data,
            filename=intake.filename,
            input_dir=job.artifacts.input_dir,
        )
        repo_note = f", repo_url={validated_repo_url}" if validated_repo_url else ""
        append_trace_event(
            job.artifacts.trace_path,
            from_state=JobState.QUEUED,
            to_state=JobState.QUEUED,
            detail=(
                f"stored input PDF {stored_path.name} "
                f"(sha256={intake.sha256}, size_bytes={intake.size_bytes}, "
                f"pages={intake.page_count}, id_source={intake.source}, "
                f"source_kind={intake.source_kind}, confirm_public={confirm_public}{repo_note})"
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
            if job.source_kind == "pdf_upload":
                if not isinstance(self.extractor, PdfClaimExtractor):
                    msg = (
                        f"Configured extractor {type(self.extractor).__name__} does not implement "
                        "PdfClaimExtractor.extract_pdf required for non-arXiv PDF uploads."
                    )
                    raise RuntimeError(msg)
                pdf_files = sorted(job.artifacts.input_dir.glob("*.pdf"))
                if not pdf_files:
                    msg = f"Missing uploaded PDF under {job.artifacts.input_dir}"
                    raise FileNotFoundError(msg)
                claims_file = self.extractor.extract_pdf(
                    pdf_files[0],
                    repo_url=job.repo_url,
                    source_sha256=job.source_sha256,
                )
            else:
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
        stmt_result = getattr(self.extractor, "last_text_statements_result", None)
        stmt_path = job.artifacts.root / TEXT_STATEMENTS_FILENAME
        if stmt_result is not None and hasattr(stmt_result, "to_dict"):
            stmt_path.write_text(
                json.dumps(stmt_result.to_dict(), indent=2) + "\n",
                encoding="utf-8",
            )
        elif type(self.extractor).__name__ == "FakeClaimExtractor":
            stmt_path.write_text(
                json.dumps(
                    {
                        "statements": [],
                        "empty_reason": "stub extractor in use",
                        "diagnostic": "Statements: none (stub extractor in use)",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        self.store.transition(
            job_id,
            JobState.AWAITING_APPROVAL,
            detail=(
                f"extracted {len(claims_file.claims)} claim(s), {len(claims_file.skipped)} skipped"
            ),
        )
        if not claims_file.claims and claims_file.skipped:
            self._finalize_skipped_only_job(job_id, claims_file)
        return claims_file

    def _verdict_paper_ids(
        self,
        job: JobRecord,
        claims_file: ClaimsFile,
    ) -> tuple[str | None, str | None, str | None]:
        if job.source_kind == "pdf_upload":
            short_sha = (job.source_sha256 or claims_file.paper.source_sha256 or "")[:12]
            prefix = f"pdf:{short_sha}"
            return prefix, None, prefix
        return None, claims_file.paper.arxiv_id, None

    def _finalize_skipped_only_job(self, job_id: str, claims_file: ClaimsFile) -> None:
        """Finalize a claims=[], non-empty skipped job via existing transitions (no execution)."""
        job = self.store.transition(
            job_id,
            JobState.RUNNING,
            detail="auto-finalizing skipped-only job; no code executed",
        )
        self.store.record_job_runner(job_id, runner_kind="none")
        paper_prefix, verdict_arxiv_id, verdict_paper_id = self._verdict_paper_ids(job, claims_file)
        verdicts = [
            skipped_to_verdict(
                item,
                index=idx,
                arxiv_id=claims_file.paper.arxiv_id,
                paper_prefix=paper_prefix,
            )
            for idx, item in enumerate(claims_file.skipped)
        ]
        verdicts_file = VerdictsFile(
            schema_version=claims_file.schema_version,
            job_id=job_id,
            arxiv_id=verdict_arxiv_id,
            paper_id=verdict_paper_id,
            created_at=utc_now_iso(),
            verdicts=verdicts,
        )
        job.artifacts.ensure_dirs()
        job.artifacts.verdicts_path.write_text(
            verdicts_file.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
        )
        job = self.store.transition(
            job_id,
            JobState.JUDGED,
            detail=f"recorded {len(verdicts)} unverifiable verdict(s); no code executed",
        )
        try:
            written = self._render_report_files(job)
        except Exception as exc:
            self._fail(job_id, "REPORTER_ERROR", str(exc))
            raise
        self.store.transition(
            job_id,
            JobState.REPORTED,
            detail=f"wrote report artifacts: {', '.join(sorted(written))}",
        )

    def approve_job(
        self,
        job_id: str,
        *,
        approved_by: str = "cli",
        selected_claim_ids: list[str] | None = None,
        install_missing_deps: bool = False,
    ) -> JobRecord:
        """Record explicit execution approval on an AWAITING_APPROVAL job."""
        job = self.store.require_job(job_id)
        claims_file: ClaimsFile | None = None
        if job.artifacts.claims_path.is_file():
            claims_file = ClaimsFile.model_validate_json(
                job.artifacts.claims_path.read_text(encoding="utf-8")
            )
            if selected_claim_ids is not None:
                valid_ids = {c.claim_id for c in claims_file.claims}
                unknown = [cid for cid in selected_claim_ids if cid not in valid_ids]
                if unknown:
                    msg = f"Unknown claim ID(s) for job {job_id}: {', '.join(unknown)}"
                    raise ValueError(msg)

        added_deps: list[str] = []
        if install_missing_deps:
            if claims_file is None:
                msg = f"Missing claims.json for job {job_id}"
                raise ValueError(msg)
            target_claims = (
                [c for c in claims_file.claims if c.claim_id in set(selected_claim_ids)]
                if selected_claim_ids
                else list(claims_file.claims)
            )
            checkout_dir_path = job.artifacts.repo_checkout_dir
            checkout_dir = checkout_dir_path if checkout_dir_path.is_dir() else None
            dep_report = inspect_job_missing_deps(
                claims_file.repo,
                target_claims,
                checkout_dir=checkout_dir,
            )
            if dep_report.status != "ok":
                msg = (
                    "Could not check missing dependencies: "
                    f"{dep_report.error or 'unknown error'}. "
                    "Uncheck the option to run with declared dependencies only."
                )
                raise ValueError(msg)
            added_deps = list(dep_report.installable_specs)

        return self.store.record_approval(
            job_id,
            approved_by=approved_by,
            selected_claim_ids=selected_claim_ids,
            install_missing_deps=bool(install_missing_deps and added_deps),
            added_dependencies=added_deps,
        )

    def cancel_job(self, job_id: str, *, detail: str = "Job cancelled by user.") -> JobRecord:
        """Transition an active or awaiting job to CANCELLED."""
        return self.store.cancel_job(job_id, detail=detail)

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

        selected_ids = job.selected_claim_ids
        if selected_ids:
            selected_set = set(selected_ids)
            claims_to_run = [c for c in claims_file.claims if c.claim_id in selected_set]
        else:
            # CLI runs without an explicit selection keep existing behaviour (run all claims).
            claims_to_run = list(claims_file.claims)

        runner_kind = classify_runner_kind(self.settings.stages.runner)
        self.store.record_job_runner(job_id, runner_kind=runner_kind)

        started = time.monotonic()
        verdicts: list[Verdict] = []
        added_deps = job.added_dependencies if job.install_missing_deps else []
        job_runner = self.build_runner_for_job(job)
        try:
            _maybe_configure_runner(
                job_runner,
                claims_file.repo,
                job.job_id,
                self.settings.runs_dir,
                added_dependencies=added_deps or None,
            )
            for claim in claims_to_run:
                if self.store.require_job(job_id).cancelled:
                    return VerdictsFile(
                        schema_version=claims_file.schema_version,
                        job_id=job_id,
                        arxiv_id=claims_file.paper.arxiv_id
                        if job.source_kind != "pdf_upload"
                        else None,
                        paper_id=None,
                        created_at=utc_now_iso(),
                        verdicts=verdicts,
                    )
                self._check_wall_budget(job_id, started)
                verdicts.append(job_runner.run(claim, self.settings.run_config))
                self._check_wall_budget(job_id, started)
        except BudgetExceededError:
            raise
        except Exception as exc:
            if self.store.require_job(job_id).cancelled:
                raise
            if _is_runner_not_configured_error(exc):
                _emit_job_failed_event(
                    job,
                    error_code=ERROR_CODE_RUNNER_NOT_CONFIGURED,
                    detail=str(exc),
                )
                self._fail(job_id, ERROR_CODE_RUNNER_NOT_CONFIGURED, str(exc))
                raise
            self._fail(job_id, "RUNNER_ERROR", str(exc))
            raise

        # Re-check cancellation before writing verdicts.json or advancing to JUDGED.
        if self.store.require_job(job_id).cancelled:
            return VerdictsFile(
                schema_version=claims_file.schema_version,
                job_id=job_id,
                arxiv_id=claims_file.paper.arxiv_id if job.source_kind != "pdf_upload" else None,
                paper_id=None,
                created_at=utc_now_iso(),
                verdicts=verdicts,
            )

        paper_prefix, verdict_arxiv_id, verdict_paper_id = self._verdict_paper_ids(job, claims_file)

        verdicts.extend(
            skipped_to_verdict(
                item,
                index=idx,
                arxiv_id=claims_file.paper.arxiv_id,
                paper_prefix=paper_prefix,
            )
            for idx, item in enumerate(claims_file.skipped)
        )

        verdicts_file = VerdictsFile(
            schema_version=claims_file.schema_version,
            job_id=job_id,
            arxiv_id=verdict_arxiv_id,
            paper_id=verdict_paper_id,
            created_at=utc_now_iso(),
            verdicts=verdicts,
        )
        if added_deps:
            requested_names = {package_name_from_spec(spec) for spec in added_deps}
            recorded_versions: dict[str, str] = {}
            for verdict in verdicts:
                for pkg_name, pkg_ver in verdict.env.packages.items():
                    norm = normalize_dist_name(pkg_name)
                    if norm in requested_names:
                        recorded_versions[norm] = pkg_ver
            if recorded_versions:
                self.store.record_added_versions(job_id, recorded_versions)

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

    def _render_report_files(self, job: JobRecord) -> dict[str, Path]:
        claims_file = ClaimsFile.model_validate_json(
            job.artifacts.claims_path.read_text(encoding="utf-8")
        )
        verdicts_file = VerdictsFile.model_validate_json(
            job.artifacts.verdicts_path.read_text(encoding="utf-8")
        )
        rendered = self.reporter.render(claims_file, verdicts_file)
        if job.source_kind == "pdf_upload":
            short_sha = (job.source_sha256 or claims_file.paper.source_sha256 or "")[:12]
            paper_label = f"pdf:{short_sha}"
            if "report.md" in rendered:
                rendered["report.md"] = rendered["report.md"].replace(
                    "- **Paper**: arXiv:None",
                    f"- **Paper**: {paper_label}",
                )
            if "report.html" in rendered:
                rendered["report.html"] = rendered["report.html"].replace("arXiv:None", paper_label)
                rendered["report.html"] = rendered["report.html"].replace(
                    "<title>Reproducibility Diff - None</title>",
                    f"<title>Reproducibility Diff - {paper_label}</title>",
                )
            source_line = f"Source: uploaded PDF (sha256 {short_sha}...)"
        else:
            source_line = format_source_line(
                arxiv_url=job.arxiv_url,
                arxiv_id=job.arxiv_id,
                trace_events=read_trace_events(job.artifacts.trace_path),
            )
        rendered = inject_source_header(rendered, source_line)
        if job.install_missing_deps and job.added_dependencies:
            rendered = inject_added_deps_header(
                rendered,
                job.added_dependencies,
                job.added_versions,
            )
        rendered = inject_text_statements_from_file(
            rendered,
            job.artifacts.root / TEXT_STATEMENTS_FILENAME,
        )
        history = self.load_overlay_history(job.job_id)
        if history:
            rendered = inject_history_section(rendered, history)

        written: dict[str, Path] = {}
        for filename, content in rendered.items():
            out_path = job.artifacts.root / filename
            out_path.write_text(content, encoding="utf-8")
            written[filename] = out_path
        return written

    def report_job(self, job_id: str) -> dict[str, Path]:
        """Render Stage 3 report artifacts and transition JUDGED -> REPORTED."""
        job = self.store.require_job(job_id)
        if job.job_state != JobState.JUDGED:
            msg = f"Cannot report job {job_id} in state {job.job_state.value}; expected JUDGED"
            raise RuntimeError(msg)

        try:
            written = self._render_report_files(job)
        except Exception as exc:
            self._fail(job_id, "REPORTER_ERROR", str(exc))
            raise

        self.store.transition(
            job_id,
            JobState.REPORTED,
            detail=f"wrote report artifacts: {', '.join(sorted(written))}",
        )
        return written

    def submit_overlay(
        self,
        job_id: str,
        source: Path | str,
        *,
        actor: str = "author",
    ) -> OverlayRecord:
        """Validate and store an untrusted overlay YAML without running or re-reading PDFs."""
        job = self.store.require_job(job_id)
        if not job.artifacts.claims_path.is_file():
            msg = f"Job {job_id} has no claims.json yet; extract claims before submitting overlays."
            raise RuntimeError(msg)

        raw_yaml = source.read_text(encoding="utf-8") if isinstance(source, Path) else source
        spec = parse_overlay_yaml(raw_yaml)
        overlay_hash = compute_overlay_hash(raw_yaml)

        claims_file = ClaimsFile.model_validate_json(
            job.artifacts.claims_path.read_text(encoding="utf-8")
        )
        if not any(claim.claim_id == spec.claim_id for claim in claims_file.claims):
            msg = f"Claim {spec.claim_id!r} not found in job {job_id} claims.json."
            raise OverlayValidationError(msg)

        overlay_probe = self.store.create_overlay(
            job_id=job_id,
            claim_id=spec.claim_id,
            overlay_hash=overlay_hash,
            overlay_path=job.artifacts.overlays_dir / "pending.yaml",
            submitted_by=actor,
        )
        stored_yaml = job.artifacts.overlay_yaml_path(overlay_probe.overlay_id)
        stored_yaml.parent.mkdir(parents=True, exist_ok=True)
        stored_yaml.write_text(raw_yaml, encoding="utf-8")
        overlay_record = self.store.set_overlay_path(overlay_probe.overlay_id, stored_yaml)
        overlay_record = self.store.transition_overlay(
            overlay_record.overlay_id,
            OverlayState.AWAITING_APPROVAL,
        )

        trace_events = read_trace_events(job.artifacts.trace_path)
        input_source = resolve_input_source_id(
            arxiv_url=job.arxiv_url,
            trace_events=trace_events,
        )
        original_ref = f"verdicts.json#{spec.claim_id}"
        limitation_notes: list[str] = []
        if spec.dependency_pins:
            limitation_notes.append(
                f"dependency_pins recorded only (frozen Claim contract): {spec.dependency_pins}"
            )
        if spec.env:
            limitation_notes.append("env overrides recorded only (frozen Claim contract)")
        note_text = "; ".join(limitation_notes)
        append_status_event(
            job.artifacts.status_log_path,
            event=OverlayState.SUBMITTED,
            overlay_id=overlay_record.overlay_id,
            overlay_hash=overlay_hash,
            actor=actor,
            claim_id=spec.claim_id,
            from_state=None,
            to_state=OverlayState.SUBMITTED,
            input_source=input_source,
            original_verdict_ref=original_ref,
            recorded_pins=spec.dependency_pins,
            recorded_env=spec.env,
            detail=note_text or "overlay submitted",
        )
        append_status_event(
            job.artifacts.status_log_path,
            event=OverlayState.AWAITING_APPROVAL,
            overlay_id=overlay_record.overlay_id,
            overlay_hash=overlay_hash,
            actor=actor,
            claim_id=spec.claim_id,
            from_state=OverlayState.SUBMITTED,
            to_state=OverlayState.AWAITING_APPROVAL,
            input_source=input_source,
            original_verdict_ref=original_ref,
            recorded_pins=spec.dependency_pins,
            recorded_env=spec.env,
            detail="waiting for explicit maintainer approval",
        )
        return overlay_record

    def approve_overlay(
        self,
        overlay_id: str,
        *,
        actor: str = "maintainer",
    ) -> tuple[OverlayRecord, Verdict | None]:
        """Approve an overlay and run a derived Claim copy through ClaimRunner."""
        overlay = self.store.require_overlay(overlay_id)
        job = self.store.require_job(overlay.job_id)
        trace_events = read_trace_events(job.artifacts.trace_path)
        input_source = resolve_input_source_id(
            arxiv_url=job.arxiv_url,
            trace_events=trace_events,
        )
        raw_yaml = Path(overlay.overlay_path).read_text(encoding="utf-8")
        spec = parse_overlay_yaml(raw_yaml)
        original_ref = f"verdicts.json#{spec.claim_id}"

        overlay = self.store.transition_overlay(
            overlay_id,
            OverlayState.APPROVED,
            decided_by=actor,
        )
        append_status_event(
            job.artifacts.status_log_path,
            event=OverlayState.APPROVED,
            overlay_id=overlay_id,
            overlay_hash=overlay.overlay_hash,
            actor=actor,
            claim_id=spec.claim_id,
            from_state=OverlayState.AWAITING_APPROVAL,
            to_state=OverlayState.APPROVED,
            input_source=input_source,
            original_verdict_ref=original_ref,
            recorded_pins=spec.dependency_pins,
            recorded_env=spec.env,
            detail="overlay approved for rerun",
        )

        claims_file = ClaimsFile.model_validate_json(
            job.artifacts.claims_path.read_text(encoding="utf-8")
        )
        target_claim = next(c for c in claims_file.claims if c.claim_id == spec.claim_id)
        derived_entry = target_claim.entry.model_copy(
            update={"argv": [*target_claim.entry.argv, *spec.extra_flags]}
        )
        derived_claim = target_claim.model_copy(update={"entry": derived_entry})

        verdict_path = job.artifacts.overlay_verdict_path(overlay_id)
        new_ref = f"overlays/{overlay_id}/{OVERLAY_VERDICT_FILENAME}#{spec.claim_id}"
        overlay_runner_kind = classify_runner_kind(self.settings.stages.runner)
        job_runner = self.build_runner_for_job(job)
        try:
            _maybe_configure_runner(
                job_runner, claims_file.repo, job.job_id, self.settings.runs_dir
            )
            verdict = job_runner.run(derived_claim, self.settings.run_config)
        except Exception as exc:
            not_configured = _is_runner_not_configured_error(exc)
            reason_text = (
                f"{ERROR_CODE_RUNNER_NOT_CONFIGURED}: {exc}" if not_configured else str(exc)
            )
            if not_configured:
                _emit_job_failed_event(
                    job,
                    error_code=ERROR_CODE_RUNNER_NOT_CONFIGURED,
                    detail=str(exc),
                )
            overlay = self.store.transition_overlay(
                overlay_id,
                OverlayState.RERUN_FAILED,
                decision_reason=reason_text,
                runner_kind=overlay_runner_kind,
            )
            append_status_event(
                job.artifacts.status_log_path,
                event=OverlayState.RERUN_FAILED,
                overlay_id=overlay_id,
                overlay_hash=overlay.overlay_hash,
                actor=actor,
                claim_id=spec.claim_id,
                from_state=OverlayState.APPROVED,
                to_state=OverlayState.RERUN_FAILED,
                input_source=input_source,
                original_verdict_ref=original_ref,
                new_verdict_ref=None,
                recorded_pins=spec.dependency_pins,
                recorded_env=spec.env,
                detail=reason_text,
            )
            if not_configured and job.job_state not in {JobState.REPORTED, JobState.FAILED}:
                self._fail(job.job_id, ERROR_CODE_RUNNER_NOT_CONFIGURED, str(exc))
            if job.job_state == JobState.REPORTED and job.artifacts.verdicts_path.is_file():
                self._render_report_files(job)
            if not_configured:
                raise
            return overlay, None

        verdict_path.parent.mkdir(parents=True, exist_ok=True)
        verdict_path.write_text(verdict.model_dump_json(indent=2) + "\n", encoding="utf-8")
        overlay = self.store.transition_overlay(
            overlay_id,
            OverlayState.RERUN_DONE,
            verdict_path=verdict_path,
            runner_kind=overlay_runner_kind,
        )
        detail_parts = [f"rerun completed with verdict {verdict.verdict.value}"]
        if spec.dependency_pins or spec.env:
            detail_parts.append(
                "pins/env were recorded only and not passed to ClaimRunner (frozen contract)"
            )
        append_status_event(
            job.artifacts.status_log_path,
            event=OverlayState.RERUN_DONE,
            overlay_id=overlay_id,
            overlay_hash=overlay.overlay_hash,
            actor=actor,
            claim_id=spec.claim_id,
            from_state=OverlayState.APPROVED,
            to_state=OverlayState.RERUN_DONE,
            input_source=input_source,
            original_verdict_ref=original_ref,
            new_verdict_ref=new_ref,
            recorded_pins=spec.dependency_pins,
            recorded_env=spec.env,
            detail="; ".join(detail_parts),
        )
        if job.job_state == JobState.REPORTED and job.artifacts.verdicts_path.is_file():
            self._render_report_files(job)
        return overlay, verdict

    def reject_overlay(
        self,
        overlay_id: str,
        *,
        actor: str = "maintainer",
        reason: str = "",
    ) -> OverlayRecord:
        """Reject an overlay without ever invoking ClaimRunner."""
        overlay = self.store.require_overlay(overlay_id)
        job = self.store.require_job(overlay.job_id)
        trace_events = read_trace_events(job.artifacts.trace_path)
        input_source = resolve_input_source_id(
            arxiv_url=job.arxiv_url,
            trace_events=trace_events,
        )
        overlay = self.store.transition_overlay(
            overlay_id,
            OverlayState.REJECTED,
            decided_by=actor,
            decision_reason=reason or "rejected by maintainer",
        )
        append_status_event(
            job.artifacts.status_log_path,
            event=OverlayState.REJECTED,
            overlay_id=overlay_id,
            overlay_hash=overlay.overlay_hash,
            actor=actor,
            claim_id=overlay.claim_id,
            from_state=OverlayState.AWAITING_APPROVAL,
            to_state=OverlayState.REJECTED,
            input_source=input_source,
            original_verdict_ref=f"verdicts.json#{overlay.claim_id}",
            new_verdict_ref=None,
            detail=reason or "rejected by maintainer",
        )
        if job.job_state == JobState.REPORTED and job.artifacts.verdicts_path.is_file():
            self._render_report_files(job)
        return overlay

    def load_overlay_history(self, job_id: str) -> dict[str, list[dict[str, str]]]:
        """Build deterministic per-claim side-by-side history rows for report rendering."""
        job = self.store.require_job(job_id)
        overlays = sorted(
            self.store.list_overlays(job_id),
            key=lambda rec: rec.overlay_id,
        )
        if not overlays or not job.artifacts.verdicts_path.is_file():
            return {}

        verdicts_file = VerdictsFile.model_validate_json(
            job.artifacts.verdicts_path.read_text(encoding="utf-8")
        )
        orig_by_claim = {v.claim_id: v for v in verdicts_file.verdicts}
        history: dict[str, list[dict[str, str]]] = {}

        for ovl in overlays:
            rows = history.setdefault(ovl.claim_id, [])
            if not rows:
                orig = orig_by_claim.get(ovl.claim_id)
                if orig is not None:
                    rows.append(
                        {
                            "label": "original",
                            "state": "ORIGINAL",
                            "verdict": orig.verdict.value,
                            "reason_code": orig.reason_code.value,
                            "measured": f"{orig.measured_agg:.4f}"
                            if orig.measured_agg is not None
                            else "n/a",
                            "delta": f"{orig.delta:+.4f}" if orig.delta is not None else "n/a",
                            "extra_flags": "none",
                            "note": "Initial sandbox verdict (unchanged).",
                        }
                    )

            spec = parse_overlay_yaml(Path(ovl.overlay_path).read_text(encoding="utf-8"))
            flags_text = " ".join(spec.extra_flags) if spec.extra_flags else "none"
            notes: list[str] = []
            if spec.dependency_pins or spec.env:
                notes.append(
                    "Pins/env recorded in status_log.jsonl only "
                    "(cannot be passed to ClaimRunner under frozen v0.1 contract)."
                )
            if ovl.decision_reason:
                notes.append(ovl.decision_reason)

            verdict_val = "n/a"
            reason_val = "n/a"
            measured_val = "n/a"
            delta_val = "n/a"
            if ovl.verdict_path and Path(ovl.verdict_path).is_file():
                ov_verdict = Verdict.model_validate_json(
                    Path(ovl.verdict_path).read_text(encoding="utf-8")
                )
                verdict_val = ov_verdict.verdict.value
                reason_val = ov_verdict.reason_code.value
                measured_val = (
                    f"{ov_verdict.measured_agg:.4f}"
                    if ov_verdict.measured_agg is not None
                    else "n/a"
                )
                delta_val = f"{ov_verdict.delta:+.4f}" if ov_verdict.delta is not None else "n/a"

            rows.append(
                {
                    "label": ovl.overlay_id,
                    "state": ovl.state,
                    "verdict": verdict_val,
                    "reason_code": reason_val,
                    "measured": measured_val,
                    "delta": delta_val,
                    "extra_flags": flags_text,
                    "note": " ".join(notes) if notes else "Constructive overlay entry.",
                }
            )

        return history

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
