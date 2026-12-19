"""Integration tests for versioned, idempotent SQLite job store migrations."""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mesh.cli import app
from mesh.orchestrator import (
    CURRENT_SCHEMA_VERSION,
    JobState,
    JobStore,
    MeshSettings,
    Orchestrator,
    SchemaVersionMismatchError,
    get_schema_version,
    migrate_database,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
NO_STAMP_PDF = REPO_ROOT / "fixtures" / "sample_no_stamp.pdf"


def _create_legacy_db(db_path: Path, runs_dir: Path, *, user_version: int = 0) -> Path:
    """Build a pre-migration SQLite DB missing the four PDF-upload columns."""
    old_artifact_dir = runs_dir / "legacy000001"
    old_artifact_dir.mkdir(parents=True, exist_ok=True)
    sentinel = old_artifact_dir / "claims.json"
    sentinel.write_text('{"legacy": true}\n', encoding="utf-8")

    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute(
            """
            CREATE TABLE jobs (
                job_id TEXT PRIMARY KEY,
                arxiv_url TEXT NOT NULL,
                arxiv_id TEXT NOT NULL,
                state TEXT NOT NULL,
                failure_reason TEXT,
                approved INTEGER NOT NULL,
                approved_at TEXT,
                approved_by TEXT,
                dropped_claims INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                artifact_dir TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO jobs (
                job_id, arxiv_url, arxiv_id, state, failure_reason,
                approved, approved_at, approved_by, dropped_claims,
                created_at, updated_at, artifact_dir
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy000001",
                "https://arxiv.org/abs/2401.01234v2",
                "2401.01234v2",
                JobState.REPORTED.value,
                None,
                1,
                "2026-12-18T12:00:00Z",
                "cli",
                0,
                "2026-12-18T11:59:00Z",
                "2026-12-18T12:01:00Z",
                str(old_artifact_dir),
            ),
        )
        conn.execute(f"PRAGMA user_version = {user_version}")
        conn.commit()
    return sentinel


def _columns_in(db_path: Path, table: str) -> set[str]:
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(row[1]) for row in rows}


def test_legacy_db_migrates_with_backup_and_preserves_jobs(tmp_path: Path) -> None:
    db_path = tmp_path / "mesh.db"
    sentinel = _create_legacy_db(db_path, tmp_path, user_version=0)

    store = JobStore(db_path)
    assert get_schema_version(store._engine) == CURRENT_SCHEMA_VERSION

    # Backup was created BEFORE migration and still holds the pre-migration schema.
    backups = sorted(tmp_path.glob("mesh.backup-*.db"))
    assert len(backups) == 1
    backup_cols = _columns_in(backups[0], "jobs")
    assert "source_kind" not in backup_cols
    assert "confirm_public" not in backup_cols

    # Old job loads cleanly with safe defaults and untouched artifact folder.
    legacy = store.require_job("legacy000001")
    assert legacy.arxiv_id == "2401.01234v2"
    assert legacy.job_state == JobState.REPORTED
    assert legacy.source_kind == "arxiv"
    assert legacy.source_sha256 is None
    assert legacy.repo_url is None
    assert legacy.confirm_public is False
    assert sentinel.read_text(encoding="utf-8") == '{"legacy": true}\n'

    # New non-arXiv PDF job can be created in the migrated DB.
    settings = MeshSettings(runs_dir=tmp_path, db_path=db_path)
    orch = Orchestrator(settings, store=store)
    new_job, _ = orch.create_job_from_pdf(NO_STAMP_PDF, confirm_public=True)
    assert new_job.source_kind == "pdf_upload"
    assert new_job.confirm_public is True
    assert store.get_job("legacy000001") is not None


def test_migration_is_idempotent_and_creates_no_extra_backup(tmp_path: Path) -> None:
    db_path = tmp_path / "mesh.db"
    _create_legacy_db(db_path, tmp_path, user_version=0)

    store = JobStore(db_path)
    backups_after_first = list(tmp_path.glob("mesh.backup-*.db"))
    assert len(backups_after_first) == 1

    # Re-running migrate_database directly changes nothing and makes no new backup.
    assert migrate_database(db_path, store._engine) is None
    assert list(tmp_path.glob("mesh.backup-*.db")) == backups_after_first
    assert get_schema_version(store._engine) == CURRENT_SCHEMA_VERSION
    assert len(store.list_jobs()) == 1


def test_newer_schema_version_fails_clearly_without_modifying_db(tmp_path: Path) -> None:
    db_path = tmp_path / "mesh.db"
    _create_legacy_db(db_path, tmp_path, user_version=999)
    before_bytes = db_path.read_bytes()

    with pytest.raises(SchemaVersionMismatchError) as exc_info:
        JobStore(db_path)

    msg = str(exc_info.value)
    assert "999" in msg
    assert str(CURRENT_SCHEMA_VERSION) in msg
    assert db_path.read_bytes() == before_bytes
    assert list(tmp_path.glob("mesh.backup-*.db")) == []


def test_fresh_db_sets_current_version_without_backup(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh.db"
    store = JobStore(db_path)
    assert get_schema_version(store._engine) == CURRENT_SCHEMA_VERSION
    assert list(tmp_path.glob("fresh.backup-*.db")) == []


def test_cli_runs_pdf_job_against_preexisting_old_db(tmp_path: Path) -> None:
    db_path = tmp_path / "mesh.db"
    sentinel = _create_legacy_db(db_path, tmp_path, user_version=0)

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "all",
            "--pdf",
            str(NO_STAMP_PDF),
            "--confirm-public",
            "--execute",
            "--runs-dir",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    new_job_dir = Path(result.output.strip())
    assert (new_job_dir / "claims.json").is_file()
    assert (new_job_dir / "verdicts.json").is_file()
    assert (new_job_dir / "report.md").is_file()

    # Old job and artifacts remain intact alongside the new PDF job.
    store = JobStore(db_path)
    assert store.get_job("legacy000001") is not None
    assert sentinel.read_text(encoding="utf-8") == '{"legacy": true}\n'
    assert len(store.list_jobs()) == 2
