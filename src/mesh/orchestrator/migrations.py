"""Versioned, idempotent SQLite migrations for the mesh job store."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Connection, Engine, text
from sqlmodel import SQLModel

CURRENT_SCHEMA_VERSION = 5

_JOBS_V2_COLUMNS: tuple[tuple[str, str], ...] = (
    ("source_kind", "TEXT NOT NULL DEFAULT 'arxiv'"),
    ("source_sha256", "TEXT DEFAULT NULL"),
    ("repo_url", "TEXT DEFAULT NULL"),
    ("confirm_public", "INTEGER NOT NULL DEFAULT 0"),
)

_JOBS_V3_COLUMNS: tuple[tuple[str, str], ...] = (
    ("selected_claim_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("cancelled", "INTEGER NOT NULL DEFAULT 0"),
)

_JOBS_V4_COLUMNS: tuple[tuple[str, str], ...] = (
    ("runner_kind", "TEXT DEFAULT NULL"),
    ("runner_owner", "TEXT DEFAULT NULL"),
)

_OVERLAYS_V4_COLUMNS: tuple[tuple[str, str], ...] = (("runner_kind", "TEXT DEFAULT NULL"),)

_JOBS_V5_COLUMNS: tuple[tuple[str, str], ...] = (
    ("install_missing_deps", "INTEGER NOT NULL DEFAULT 0"),
    ("added_dependencies_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("added_versions_json", "TEXT NOT NULL DEFAULT '{}'"),
)


class SchemaVersionMismatchError(RuntimeError):
    """Raised when an existing SQLite DB schema is newer than supported by this code."""


def get_schema_version(engine: Engine) -> int:
    """Read SQLite PRAGMA user_version from the database."""
    with engine.connect() as conn:
        value = conn.execute(text("PRAGMA user_version")).scalar()
    return int(value or 0)


def _set_schema_version(conn: Connection, version: int) -> None:
    conn.execute(text(f"PRAGMA user_version = {int(version)}"))


def _table_exists(conn: Connection, table_name: str) -> bool:
    row = conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name=:name"),
        {"name": table_name},
    ).fetchone()
    return row is not None


def _table_columns(conn: Connection, table_name: str) -> set[str]:
    rows = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
    return {str(row[1]) for row in rows}


def _backup_path_for(db_path: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    candidate = db_path.with_name(f"{db_path.stem}.backup-{stamp}{db_path.suffix}")
    counter = 1
    while candidate.exists():
        candidate = db_path.with_name(f"{db_path.stem}.backup-{stamp}-{counter}{db_path.suffix}")
        counter += 1
    return candidate


def backup_database(db_path: Path) -> Path:
    """Create a consistent timestamped backup copy of an existing SQLite database."""
    dest_path = _backup_path_for(db_path)
    with (
        contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as src,
        contextlib.closing(sqlite3.connect(str(dest_path))) as dst,
    ):
        src.backup(dst)
    return dest_path


def _migrate_v1_baseline(conn: Connection) -> None:
    """Ensure baseline tables exist without modifying existing rows."""
    SQLModel.metadata.create_all(bind=conn)


def _migrate_v2_pdf_upload_columns(conn: Connection) -> None:
    """Idempotently add non-arXiv PDF columns to the jobs table with safe defaults."""
    if not _table_exists(conn, "jobs"):
        SQLModel.metadata.create_all(bind=conn)
        return

    existing = _table_columns(conn, "jobs")
    for col_name, col_def in _JOBS_V2_COLUMNS:
        if col_name not in existing:
            conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_def}"))
    # Ensure auxiliary tables (e.g. overlays) also exist for very old databases.
    SQLModel.metadata.create_all(bind=conn)


def _migrate_v3_api_ui_columns(conn: Connection) -> None:
    """Idempotently add selected_claim_ids_json and cancelled columns to jobs."""
    if not _table_exists(conn, "jobs"):
        SQLModel.metadata.create_all(bind=conn)
        return

    existing = _table_columns(conn, "jobs")
    for col_name, col_def in _JOBS_V3_COLUMNS:
        if col_name not in existing:
            conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_def}"))
    SQLModel.metadata.create_all(bind=conn)


def _migrate_v4_runner_provenance_columns(conn: Connection) -> None:
    """Idempotently add runner_kind and runner_owner columns for runner provenance."""
    if not _table_exists(conn, "jobs"):
        SQLModel.metadata.create_all(bind=conn)
        return

    existing_jobs = _table_columns(conn, "jobs")
    for col_name, col_def in _JOBS_V4_COLUMNS:
        if col_name not in existing_jobs:
            conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_def}"))

    if not _table_exists(conn, "overlays"):
        SQLModel.metadata.create_all(bind=conn)
    else:
        existing_overlays = _table_columns(conn, "overlays")
        for col_name, col_def in _OVERLAYS_V4_COLUMNS:
            if col_name not in existing_overlays:
                conn.execute(text(f"ALTER TABLE overlays ADD COLUMN {col_name} {col_def}"))


def _migrate_v5_added_deps_columns(conn: Connection) -> None:
    """Idempotently add opt-in added-dependency provenance columns to jobs."""
    if not _table_exists(conn, "jobs"):
        SQLModel.metadata.create_all(bind=conn)
        return

    existing_jobs = _table_columns(conn, "jobs")
    for col_name, col_def in _JOBS_V5_COLUMNS:
        if col_name not in existing_jobs:
            conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_def}"))


MIGRATIONS: tuple[tuple[int, Callable[[Connection], None]], ...] = (
    (1, _migrate_v1_baseline),
    (2, _migrate_v2_pdf_upload_columns),
    (3, _migrate_v3_api_ui_columns),
    (4, _migrate_v4_runner_provenance_columns),
    (5, _migrate_v5_added_deps_columns),
)


def migrate_database(db_path: Path, engine: Engine) -> Path | None:
    """Apply pending ordered migrations to db_path.

    Returns the backup file path when an existing older database was backed up and migrated,
    or None when the database was brand new or already at CURRENT_SCHEMA_VERSION.
    """
    with engine.connect() as conn:
        has_jobs = _table_exists(conn, "jobs")
        current_version = int(conn.execute(text("PRAGMA user_version")).scalar() or 0)

    if current_version > CURRENT_SCHEMA_VERSION:
        msg = (
            f"Database {db_path} uses schema version {current_version}, which is newer than "
            f"this version of mesh supports ({CURRENT_SCHEMA_VERSION}). "
            "Upgrade mesh before opening this database."
        )
        raise SchemaVersionMismatchError(msg)

    if not has_jobs:
        with engine.begin() as conn:
            SQLModel.metadata.create_all(bind=conn)
            _set_schema_version(conn, CURRENT_SCHEMA_VERSION)
        return None

    if current_version == CURRENT_SCHEMA_VERSION:
        return None

    backup_path = backup_database(db_path)
    with engine.begin() as conn:
        for target_version, migration_fn in MIGRATIONS:
            if target_version > current_version:
                migration_fn(conn)
                _set_schema_version(conn, target_version)
    return backup_path
