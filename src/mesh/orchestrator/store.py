"""SQLModel SQLite job store and per-job artifact layout."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import event
from sqlmodel import Field, Session, SQLModel, create_engine, select

from mesh.orchestrator.events import EVENTS_FILENAME
from mesh.orchestrator.migrations import migrate_database
from mesh.orchestrator.overlays import (
    OVERLAY_FILENAME,
    OVERLAY_VERDICT_FILENAME,
    STATUS_LOG_FILENAME,
    OverlayState,
    assert_overlay_transition,
)
from mesh.orchestrator.states import (
    InvalidTransitionError,
    JobState,
    append_trace_event,
    assert_transition,
    redact_secrets,
    utc_now_iso,
)

RUN_LOCK_FILENAME = ".run.lock"


class _KeepType:
    """Sentinel distinguishing omitted optional fields from explicit None."""


_KEEP: Any = _KeepType()


@dataclass(frozen=True)
class JobArtifacts:
    """Paths for every artifact under runs/<job_id>/."""

    root: Path

    @property
    def claims_path(self) -> Path:
        return self.root / "claims.json"

    @property
    def verdicts_path(self) -> Path:
        return self.root / "verdicts.json"

    @property
    def runs_subdir(self) -> Path:
        return self.root / "runs"

    @property
    def input_dir(self) -> Path:
        return self.root / "input"

    @property
    def source_tables_path(self) -> Path:
        return self.root / "source_tables.json"

    @property
    def repo_checkout_dir(self) -> Path:
        return self.root / "repo_checkout"

    @property
    def report_md_path(self) -> Path:
        return self.root / "report.md"

    @property
    def report_html_path(self) -> Path:
        return self.root / "report.html"

    @property
    def trace_path(self) -> Path:
        return self.root / "trace.jsonl"

    @property
    def events_path(self) -> Path:
        return self.root / EVENTS_FILENAME

    @property
    def status_log_path(self) -> Path:
        return self.root / STATUS_LOG_FILENAME

    @property
    def run_lock_path(self) -> Path:
        return self.root / RUN_LOCK_FILENAME

    @property
    def overlays_dir(self) -> Path:
        return self.root / "overlays"

    def overlay_dir(self, overlay_id: str) -> Path:
        return self.overlays_dir / overlay_id

    def overlay_yaml_path(self, overlay_id: str) -> Path:
        return self.overlay_dir(overlay_id) / OVERLAY_FILENAME

    def overlay_verdict_path(self, overlay_id: str) -> Path:
        return self.overlay_dir(overlay_id) / OVERLAY_VERDICT_FILENAME

    def ensure_dirs(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.runs_subdir.mkdir(parents=True, exist_ok=True)


class JobRecord(SQLModel, table=True):
    """Persisted state for a single mesh job."""

    __tablename__ = "jobs"

    job_id: str = Field(primary_key=True)
    arxiv_url: str
    arxiv_id: str
    state: str = Field(default=JobState.QUEUED.value)
    failure_reason: str | None = Field(default=None)
    approved: bool = Field(default=False)
    approved_at: str | None = Field(default=None)
    approved_by: str | None = Field(default=None)
    dropped_claims: int = Field(default=0)
    created_at: str
    updated_at: str
    artifact_dir: str
    source_kind: str = Field(default="arxiv")
    source_sha256: str | None = Field(default=None)
    repo_url: str | None = Field(default=None)
    confirm_public: bool = Field(default=False)
    selected_claim_ids_json: str = Field(default="[]")
    cancelled: bool = Field(default=False)
    runner_kind: str | None = Field(default=None)
    runner_owner: str | None = Field(default=None)
    install_missing_deps: bool = Field(default=False)
    added_dependencies_json: str = Field(default="[]")
    added_versions_json: str = Field(default="{}")

    @property
    def added_dependencies(self) -> list[str]:
        try:
            raw = json.loads(self.added_dependencies_json)
        except (TypeError, json.JSONDecodeError):
            return []
        if not isinstance(raw, list):
            return []
        return [str(item) for item in raw if isinstance(item, str) and item.strip()]

    @property
    def added_versions(self) -> dict[str, str]:
        try:
            raw = json.loads(self.added_versions_json)
        except (TypeError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v) for k, v in raw.items()}

    @property
    def selected_claim_ids(self) -> list[str]:
        try:
            raw = json.loads(self.selected_claim_ids_json)
        except (TypeError, json.JSONDecodeError):
            return []
        if not isinstance(raw, list):
            return []
        return [str(item) for item in raw]

    @property
    def job_state(self) -> JobState:
        return JobState(self.state)

    @property
    def artifacts(self) -> JobArtifacts:
        return JobArtifacts(Path(self.artifact_dir))


class OverlayRecord(SQLModel, table=True):
    """Persisted metadata and lifecycle state for an author overlay."""

    __tablename__ = "overlays"

    overlay_id: str = Field(primary_key=True)
    job_id: str = Field(index=True)
    claim_id: str
    overlay_hash: str
    state: str = Field(default=OverlayState.SUBMITTED.value)
    overlay_path: str
    verdict_path: str | None = Field(default=None)
    submitted_by: str
    decided_by: str | None = Field(default=None)
    decision_reason: str | None = Field(default=None)
    runner_kind: str | None = Field(default=None)
    created_at: str
    updated_at: str

    @property
    def overlay_state(self) -> OverlayState:
        return OverlayState(self.state)


class JobStore:
    """SQLite-backed store managing JobRecord persistence and trace logs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False, "timeout": 5.0},
        )

        @event.listens_for(self._engine, "connect")
        def _set_sqlite_busy_timeout(dbapi_conn: Any, _record: Any) -> None:
            cursor = dbapi_conn.cursor()
            try:
                cursor.execute("PRAGMA busy_timeout = 5000")
            finally:
                cursor.close()

        migrate_database(self.db_path, self._engine)

    def create_job(
        self,
        *,
        arxiv_url: str,
        arxiv_id: str,
        runs_dir: Path,
        job_id: str | None = None,
        source_kind: str = "arxiv",
        source_sha256: str | None = None,
        repo_url: str | None = None,
        confirm_public: bool = False,
    ) -> JobRecord:
        resolved_id = job_id or uuid4().hex[:12]
        artifact_root = (runs_dir / resolved_id).resolve()
        artifacts = JobArtifacts(artifact_root)
        artifacts.ensure_dirs()

        now = utc_now_iso()
        record = JobRecord(
            job_id=resolved_id,
            arxiv_url=arxiv_url,
            arxiv_id=arxiv_id,
            state=JobState.QUEUED.value,
            created_at=now,
            updated_at=now,
            artifact_dir=str(artifact_root),
            source_kind=source_kind,
            source_sha256=source_sha256,
            repo_url=repo_url,
            confirm_public=confirm_public,
        )
        with self._write_lock, Session(self._engine) as session:
            session.add(record)
            session.commit()
            session.refresh(record)

        append_trace_event(
            artifacts.trace_path,
            from_state=None,
            to_state=JobState.QUEUED,
            detail=f"created job for {arxiv_url}",
        )
        return record

    def get_job(self, job_id: str) -> JobRecord | None:
        with Session(self._engine) as session:
            return session.get(JobRecord, job_id)

    def require_job(self, job_id: str) -> JobRecord:
        record = self.get_job(job_id)
        if record is None:
            msg = f"Job not found: {job_id}"
            raise KeyError(msg)
        return record

    def list_jobs(
        self,
        state: JobState | None = None,
        *,
        source_kind: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[JobRecord]:
        with Session(self._engine) as session:
            stmt = select(JobRecord)
            if state is not None:
                stmt = stmt.where(JobRecord.state == state.value)
            if source_kind is not None:
                stmt = stmt.where(JobRecord.source_kind == source_kind)
            stmt = stmt.order_by(JobRecord.created_at.desc(), JobRecord.job_id.desc())  # type: ignore[attr-defined]
            if offset > 0:
                stmt = stmt.offset(offset)
            if limit is not None:
                stmt = stmt.limit(limit)
            return list(session.exec(stmt).all())

    def count_jobs(
        self,
        state: JobState | None = None,
        *,
        source_kind: str | None = None,
    ) -> int:
        with Session(self._engine) as session:
            stmt = select(JobRecord)
            if state is not None:
                stmt = stmt.where(JobRecord.state == state.value)
            if source_kind is not None:
                stmt = stmt.where(JobRecord.source_kind == source_kind)
            return len(session.exec(stmt).all())

    def transition(
        self,
        job_id: str,
        to_state: JobState,
        detail: str = "",
        *,
        failure_reason: str | None = None,
    ) -> JobRecord:
        with self._write_lock, Session(self._engine) as session:
            record = session.get(JobRecord, job_id)
            if record is None:
                msg = f"Job not found: {job_id}"
                raise KeyError(msg)

            from_state = JobState(record.state)
            assert_transition(from_state, to_state)

            record.state = to_state.value
            record.updated_at = utc_now_iso()
            if failure_reason is not None:
                record.failure_reason = redact_secrets(failure_reason)
            session.add(record)
            session.commit()
            session.refresh(record)

        append_trace_event(
            record.artifacts.trace_path,
            from_state=from_state,
            to_state=to_state,
            detail=detail or (failure_reason or ""),
        )
        return record

    def record_approval(
        self,
        job_id: str,
        *,
        approved_by: str = "cli",
        selected_claim_ids: list[str] | None = None,
        install_missing_deps: bool = False,
        added_dependencies: list[str] | None = None,
    ) -> JobRecord:
        with self._write_lock, Session(self._engine) as session:
            record = session.get(JobRecord, job_id)
            if record is None:
                msg = f"Job not found: {job_id}"
                raise KeyError(msg)

            current = JobState(record.state)
            if current != JobState.AWAITING_APPROVAL:
                msg = (
                    f"Cannot approve job {job_id} in state {current.value}; "
                    f"expected {JobState.AWAITING_APPROVAL.value}"
                )
                raise InvalidTransitionError(msg)

            now = utc_now_iso()
            record.approved = True
            record.approved_at = now
            record.approved_by = approved_by
            if selected_claim_ids is not None:
                record.selected_claim_ids_json = json.dumps(selected_claim_ids)
            record.install_missing_deps = bool(install_missing_deps)
            if added_dependencies is not None:
                record.added_dependencies_json = json.dumps(list(added_dependencies))
            record.updated_at = now
            session.add(record)
            session.commit()
            session.refresh(record)

        count_note = (
            f" ({len(selected_claim_ids)} claim(s))" if selected_claim_ids is not None else ""
        )
        deps_note = (
            f"; added deps: {', '.join(added_dependencies)}"
            if install_missing_deps and added_dependencies
            else ""
        )
        append_trace_event(
            record.artifacts.trace_path,
            from_state=JobState.AWAITING_APPROVAL,
            to_state=JobState.AWAITING_APPROVAL,
            detail=f"approved by {approved_by}{count_note}{deps_note}",
        )
        return record

    def record_added_versions(
        self,
        job_id: str,
        versions: dict[str, str],
    ) -> JobRecord:
        with self._write_lock, Session(self._engine) as session:
            record = session.get(JobRecord, job_id)
            if record is None:
                msg = f"Job not found: {job_id}"
                raise KeyError(msg)
            record.added_versions_json = json.dumps(dict(sorted(versions.items())))
            record.updated_at = utc_now_iso()
            session.add(record)
            session.commit()
            session.refresh(record)
        return record

    def cancel_job(self, job_id: str, *, detail: str = "Job cancelled by user.") -> JobRecord:
        with self._write_lock, Session(self._engine) as session:
            record = session.get(JobRecord, job_id)
            if record is None:
                msg = f"Job not found: {job_id}"
                raise KeyError(msg)

            from_state = JobState(record.state)
            assert_transition(from_state, JobState.CANCELLED)

            record.state = JobState.CANCELLED.value
            record.cancelled = True
            record.runner_owner = None
            record.updated_at = utc_now_iso()
            session.add(record)
            session.commit()
            session.refresh(record)

        append_trace_event(
            record.artifacts.trace_path,
            from_state=from_state,
            to_state=JobState.CANCELLED,
            detail=detail,
        )
        return record

    def record_job_runner(
        self,
        job_id: str,
        *,
        runner_kind: str | None = _KEEP,
        runner_owner: str | None = _KEEP,
    ) -> JobRecord:
        with self._write_lock, Session(self._engine) as session:
            record = session.get(JobRecord, job_id)
            if record is None:
                msg = f"Job not found: {job_id}"
                raise KeyError(msg)
            if runner_kind is not _KEEP:
                record.runner_kind = runner_kind
            if runner_owner is not _KEEP:
                record.runner_owner = runner_owner
            record.updated_at = utc_now_iso()
            session.add(record)
            session.commit()
            session.refresh(record)
        return record

    def record_dropped_claims(self, job_id: str, count: int) -> JobRecord:
        with self._write_lock, Session(self._engine) as session:
            record = session.get(JobRecord, job_id)
            if record is None:
                msg = f"Job not found: {job_id}"
                raise KeyError(msg)
            record.dropped_claims = count
            record.updated_at = utc_now_iso()
            session.add(record)
            session.commit()
            session.refresh(record)
        return record

    def save_seeded_job(self, record: JobRecord) -> JobRecord:
        """Persist a pre-populated JobRecord (used by recovery/crash tests)."""
        record.artifacts.ensure_dirs()
        with self._write_lock, Session(self._engine) as session:
            session.add(record)
            session.commit()
            session.refresh(record)
        return record

    def create_overlay(
        self,
        *,
        job_id: str,
        claim_id: str,
        overlay_hash: str,
        overlay_path: Path,
        submitted_by: str,
        overlay_id: str | None = None,
    ) -> OverlayRecord:
        resolved_id = overlay_id or f"ovl-{uuid4().hex[:10]}"
        now = utc_now_iso()
        record = OverlayRecord(
            overlay_id=resolved_id,
            job_id=job_id,
            claim_id=claim_id,
            overlay_hash=overlay_hash,
            state=OverlayState.SUBMITTED.value,
            overlay_path=str(overlay_path),
            submitted_by=submitted_by,
            created_at=now,
            updated_at=now,
        )
        with self._write_lock, Session(self._engine) as session:
            session.add(record)
            session.commit()
            session.refresh(record)
        return record

    def get_overlay(self, overlay_id: str) -> OverlayRecord | None:
        with Session(self._engine) as session:
            return session.get(OverlayRecord, overlay_id)

    def require_overlay(self, overlay_id: str) -> OverlayRecord:
        record = self.get_overlay(overlay_id)
        if record is None:
            msg = f"Overlay not found: {overlay_id}"
            raise KeyError(msg)
        return record

    def list_overlays(self, job_id: str | None = None) -> list[OverlayRecord]:
        with Session(self._engine) as session:
            stmt = select(OverlayRecord)
            if job_id is not None:
                stmt = stmt.where(OverlayRecord.job_id == job_id)
            return list(session.exec(stmt).all())

    def set_overlay_path(self, overlay_id: str, overlay_path: Path) -> OverlayRecord:
        with self._write_lock, Session(self._engine) as session:
            record = session.get(OverlayRecord, overlay_id)
            if record is None:
                msg = f"Overlay not found: {overlay_id}"
                raise KeyError(msg)
            record.overlay_path = str(overlay_path)
            record.updated_at = utc_now_iso()
            session.add(record)
            session.commit()
            session.refresh(record)
        return record

    def transition_overlay(
        self,
        overlay_id: str,
        to_state: OverlayState,
        *,
        decided_by: str | None = None,
        decision_reason: str | None = None,
        verdict_path: Path | None = None,
        runner_kind: str | None = _KEEP,
    ) -> OverlayRecord:
        with self._write_lock, Session(self._engine) as session:
            record = session.get(OverlayRecord, overlay_id)
            if record is None:
                msg = f"Overlay not found: {overlay_id}"
                raise KeyError(msg)
            current = OverlayState(record.state)
            assert_overlay_transition(current, to_state)
            record.state = to_state.value
            record.updated_at = utc_now_iso()
            if decided_by is not None:
                record.decided_by = decided_by
            if decision_reason is not None:
                record.decision_reason = redact_secrets(decision_reason)
            if verdict_path is not None:
                record.verdict_path = str(verdict_path)
            if runner_kind is not _KEEP:
                record.runner_kind = runner_kind
            session.add(record)
            session.commit()
            session.refresh(record)
        return record
