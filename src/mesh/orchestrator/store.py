"""SQLModel SQLite job store and per-job artifact layout."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sqlmodel import Field, Session, SQLModel, create_engine, select

from mesh.orchestrator.states import (
    InvalidTransitionError,
    JobState,
    append_trace_event,
    assert_transition,
    redact_secrets,
    utc_now_iso,
)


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
    def report_md_path(self) -> Path:
        return self.root / "report.md"

    @property
    def report_html_path(self) -> Path:
        return self.root / "report.html"

    @property
    def trace_path(self) -> Path:
        return self.root / "trace.jsonl"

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

    @property
    def job_state(self) -> JobState:
        return JobState(self.state)

    @property
    def artifacts(self) -> JobArtifacts:
        return JobArtifacts(Path(self.artifact_dir))


class JobStore:
    """SQLite-backed store managing JobRecord persistence and trace logs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False},
        )
        SQLModel.metadata.create_all(self._engine)

    def create_job(
        self,
        *,
        arxiv_url: str,
        arxiv_id: str,
        runs_dir: Path,
        job_id: str | None = None,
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
        )
        with Session(self._engine) as session:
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

    def list_jobs(self, state: JobState | None = None) -> list[JobRecord]:
        with Session(self._engine) as session:
            stmt = select(JobRecord)
            if state is not None:
                stmt = stmt.where(JobRecord.state == state.value)
            return list(session.exec(stmt).all())

    def transition(
        self,
        job_id: str,
        to_state: JobState,
        detail: str = "",
        *,
        failure_reason: str | None = None,
    ) -> JobRecord:
        with Session(self._engine) as session:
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

    def record_approval(self, job_id: str, *, approved_by: str = "cli") -> JobRecord:
        with Session(self._engine) as session:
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
            record.updated_at = now
            session.add(record)
            session.commit()
            session.refresh(record)

        append_trace_event(
            record.artifacts.trace_path,
            from_state=JobState.AWAITING_APPROVAL,
            to_state=JobState.AWAITING_APPROVAL,
            detail=f"approved by {approved_by}",
        )
        return record

    def record_dropped_claims(self, job_id: str, count: int) -> JobRecord:
        with Session(self._engine) as session:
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
        with Session(self._engine) as session:
            session.add(record)
            session.commit()
            session.refresh(record)
        return record
