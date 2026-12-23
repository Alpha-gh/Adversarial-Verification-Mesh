"""Helpers for safe repo file previews, source table grids, and benchmark views."""

from __future__ import annotations

import codecs
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from http.client import HTTPMessage
from pathlib import Path, PurePosixPath
from typing import IO, Any
from urllib.parse import unquote

from mesh.ingest.github_guard import parse_github_repo_url

DEFAULT_MAX_REPO_FILE_BYTES = 128 * 1024
DEFAULT_GITHUB_PREVIEW_TIMEOUT_S = 15.0
RAW_GITHUB_HOST = "raw.githubusercontent.com"
_RAW_GITHUB_USER_AGENT = "mesh-reproducibility-bot/0.1"
SOURCE_TABLES_FILENAME = "source_tables.json"
REPO_CHECKOUT_DIRNAME = "repo_checkout"
EVAL_REPORT_FILENAME = "eval_report.json"

_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

GitHubPreviewGetFn = Callable[[str, int], tuple[int, bytes]]


class InvalidRepoPathError(ValueError):
    """Raised when a requested repo preview path is absolute, encoded, or traverses upward."""


class InvalidCommitShaError(ValueError):
    """Raised when a pinned commit SHA is missing or not a valid hex SHA."""


class BinaryRepoFileError(ValueError):
    """Raised when a requested repo preview file contains binary (non-UTF-8) data."""


class RepoPreviewRateLimitError(RuntimeError):
    """Raised when raw.githubusercontent.com responds with HTTP 403 or 429."""


class RepoPreviewFetchError(RuntimeError):
    """Raised when fetching a single file preview from GitHub fails or redirects off-host."""


def validate_repo_relative_path(raw_path: str) -> PurePosixPath:
    """Validate and normalize a relative POSIX path inside a pinned repository checkout."""
    if not raw_path or not raw_path.strip():
        msg = "Repository file path must not be empty."
        raise InvalidRepoPathError(msg)

    # Reject raw and repeatedly URL-decoded traversal or separator tricks.
    candidates = [raw_path]
    decoded = raw_path
    for _ in range(3):
        next_decoded = unquote(decoded)
        if next_decoded == decoded:
            break
        candidates.append(next_decoded)
        decoded = next_decoded

    for candidate in candidates:
        if "\x00" in candidate:
            msg = "Repository file path must not contain null bytes."
            raise InvalidRepoPathError(msg)
        if "\\" in candidate:
            msg = f"Backslashes are not allowed in repository paths: {raw_path!r}"
            raise InvalidRepoPathError(msg)
        if candidate.startswith("/"):
            msg = f"Absolute repository paths are not allowed: {raw_path!r}"
            raise InvalidRepoPathError(msg)
        if _WIN_DRIVE_RE.match(candidate):
            msg = f"Windows drive-letter paths are not allowed: {raw_path!r}"
            raise InvalidRepoPathError(msg)
        segments = candidate.split("/")
        if ".." in segments:
            msg = f"Parent directory traversal ('..') is not allowed: {raw_path!r}"
            raise InvalidRepoPathError(msg)

    cleaned_parts = [seg for seg in raw_path.split("/") if seg and seg != "."]
    if not cleaned_parts:
        msg = f"Repository file path must point to a file: {raw_path!r}"
        raise InvalidRepoPathError(msg)

    return PurePosixPath(*cleaned_parts)


def _decode_text_preview(
    raw_bytes: bytes,
    rel_path: PurePosixPath,
    max_bytes: int,
) -> tuple[str, str, bool]:
    truncated = len(raw_bytes) > max_bytes
    chunk = raw_bytes[:max_bytes]
    if b"\x00" in chunk:
        msg = f"Binary files are not supported for preview: {rel_path.as_posix()!r}"
        raise BinaryRepoFileError(msg)

    try:
        if truncated:
            # Handle a multi-byte UTF-8 character split at the exact byte cap.
            decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
            text = decoder.decode(chunk, final=False)
        else:
            text = chunk.decode("utf-8")
    except UnicodeDecodeError as exc:
        msg = f"Binary or non-UTF-8 file cannot be previewed: {rel_path.as_posix()!r}"
        raise BinaryRepoFileError(msg) from exc

    return rel_path.as_posix(), text, truncated


def _validate_raw_github_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host != RAW_GITHUB_HOST:
        msg = f"Blocked GitHub preview request to disallowed URL host: {host or '<empty>'!r}"
        raise RepoPreviewFetchError(msg)


class _SameHostRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block any HTTP redirect that leaves https://raw.githubusercontent.com."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_raw_github_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _default_raw_github_get(
    url: str,
    max_bytes: int,
    *,
    timeout_s: float = DEFAULT_GITHUB_PREVIEW_TIMEOUT_S,
) -> tuple[int, bytes]:
    _validate_raw_github_url(url)
    # Deliberately send no Authorization header or credentials for public file previews.
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _RAW_GITHUB_USER_AGENT},
        method="GET",
    )
    opener = urllib.request.build_opener(_SameHostRedirectHandler())
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            status = int(resp.status)
            body = resp.read(max_bytes + 1)
            return status, body
    except urllib.error.HTTPError as exc:
        return int(exc.code), b""
    except RepoPreviewFetchError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        msg = f"Failed to fetch file preview from GitHub: {exc}"
        raise RepoPreviewFetchError(msg) from exc


def fetch_github_repo_file_preview(
    repo_url: str,
    commit: str,
    raw_path: str,
    *,
    max_bytes: int = DEFAULT_MAX_REPO_FILE_BYTES,
    http_get: GitHubPreviewGetFn | None = None,
    timeout_s: float = DEFAULT_GITHUB_PREVIEW_TIMEOUT_S,
) -> tuple[str, str, bool]:
    """Fetch a single bounded UTF-8 file preview from a public GitHub repo at a pinned commit.

    Never clones repositories, never sends authorization headers or keys, and never
    follows redirects away from ``https://raw.githubusercontent.com``.
    """
    rel_path = validate_repo_relative_path(raw_path)
    parsed_repo = parse_github_repo_url(repo_url)
    cleaned_commit = commit.strip()
    if not _COMMIT_SHA_RE.fullmatch(cleaned_commit):
        msg = f"Repository commit must be a valid hex SHA (7-40 chars), got {commit!r}."
        raise InvalidCommitShaError(msg)

    quoted_path = "/".join(urllib.parse.quote(part, safe="") for part in rel_path.parts)
    url = f"https://{RAW_GITHUB_HOST}/{parsed_repo.owner}/{parsed_repo.repo}/{cleaned_commit}/{quoted_path}"

    if http_get is not None:
        status, raw_bytes = http_get(url, max_bytes)
    else:
        status, raw_bytes = _default_raw_github_get(url, max_bytes, timeout_s=timeout_s)

    if status == 404:
        msg = f"File not found in repository at commit {cleaned_commit}: {rel_path.as_posix()!r}"
        raise FileNotFoundError(msg)
    if status in {403, 429}:
        msg = (
            f"GitHub rate limit or forbidden response (HTTP {status}) for {rel_path.as_posix()!r}."
        )
        raise RepoPreviewRateLimitError(msg)
    if status != 200:
        msg = f"Unexpected HTTP {status} fetching {rel_path.as_posix()!r} from GitHub."
        raise RepoPreviewFetchError(msg)

    return _decode_text_preview(raw_bytes, rel_path, max_bytes)


def read_repo_file_preview(
    checkout_dir: Path,
    raw_path: str,
    *,
    max_bytes: int = DEFAULT_MAX_REPO_FILE_BYTES,
) -> tuple[str, str, bool]:
    """Read a bounded UTF-8 text preview from a local pinned repository checkout."""
    rel_path = validate_repo_relative_path(raw_path)

    if not checkout_dir.is_dir():
        msg = f"Repository checkout not available locally for {rel_path.as_posix()!r}."
        raise FileNotFoundError(msg)

    root_resolved = checkout_dir.resolve()
    target = (root_resolved / Path(*rel_path.parts)).resolve()
    if not target.is_relative_to(root_resolved):
        msg = f"Repository file path escapes checkout root: {raw_path!r}"
        raise InvalidRepoPathError(msg)

    if not target.is_file():
        msg = f"File not found in repository checkout: {rel_path.as_posix()!r}"
        raise FileNotFoundError(msg)

    with target.open("rb") as handle:
        raw_bytes = handle.read(max_bytes + 1)

    return _decode_text_preview(raw_bytes, rel_path, max_bytes)


def _slugify_table_id(label: str) -> str:
    slug = _SLUG_RE.sub("-", label.strip().lower()).strip("-")
    return slug or "table"


def build_source_tables(
    source_tables_path: Path, claims_data: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return parsed table grids from source_tables.json or reconstruct from claims.json."""
    if source_tables_path.is_file():
        try:
            raw = json.loads(source_tables_path.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("tables"), list):
            return [entry for entry in raw["tables"] if isinstance(entry, dict)]
        if isinstance(raw, list):
            return [entry for entry in raw if isinstance(entry, dict)]

    grouped: dict[str, dict[str, Any]] = {}
    claims = claims_data.get("claims")
    if not isinstance(claims, list):
        return []

    for claim in claims:
        if not isinstance(claim, dict):
            continue
        paper_ref = claim.get("paper_ref")
        if not isinstance(paper_ref, dict):
            continue
        label = str(paper_ref.get("table", "")).strip() or "Table"
        row_label = str(paper_ref.get("row_label", ""))
        col_label = str(paper_ref.get("column_label", ""))
        cell_text = str(paper_ref.get("cell_text", ""))
        claim_id = str(claim.get("claim_id", "")) or None

        bucket = grouped.get(label)
        if bucket is None:
            bucket = {
                "table_id": _slugify_table_id(label),
                "label": label,
                "caption": "",
                "column_headers": [],
                "row_headers": [],
                "cells": [],
            }
            grouped[label] = bucket

        col_headers: list[str] = bucket["column_headers"]
        row_headers: list[str] = bucket["row_headers"]
        if col_label not in col_headers:
            col_headers.append(col_label)
        if row_label not in row_headers:
            row_headers.append(row_label)

        bucket["cells"].append(
            {
                "row": row_headers.index(row_label),
                "col": col_headers.index(col_label),
                "text": cell_text,
                "is_bold": False,
                "claim_id": claim_id,
            }
        )

    return list(grouped.values())


def load_benchmark_response(report_path: Path) -> dict[str, Any]:
    """Load persisted eval_report.json into the /api/benchmark response envelope."""
    if not report_path.is_file():
        return {
            "metrics": None,
            "confusion_matrix": None,
            "cases": [],
            "ran_at": None,
            "is_demo": False,
        }

    raw = json.loads(report_path.read_bytes().decode("utf-8"))
    raw_metrics = raw.get("metrics")
    if isinstance(raw_metrics, dict):
        metrics_payload: dict[str, Any] | None = {
            "true_mismatch_recall": raw_metrics.get("true_mismatch_recall", "n/a"),
            "false_alarm_rate": raw_metrics.get("false_alarm_rate", "n/a"),
            "build_recovery_rate": raw_metrics.get("build_recovery_rate", "n/a"),
            "mean_cost_usd": raw_metrics.get("mean_cost_usd", "n/a"),
            "mean_runtime_s": raw_metrics.get(
                "mean_runtime_s", raw_metrics.get("mean_wall_s", "n/a")
            ),
        }
        confusion_matrix = raw_metrics.get("confusion_matrix")
    else:
        metrics_payload = None
        confusion_matrix = None

    ran_at = raw.get("ran_at")
    if not isinstance(ran_at, str) or not ran_at.strip():
        mtime = datetime.fromtimestamp(report_path.stat().st_mtime, tz=UTC)
        ran_at = mtime.isoformat().replace("+00:00", "Z")

    raw_cases = raw.get("cases")
    cases = [c for c in raw_cases if isinstance(c, dict)] if isinstance(raw_cases, list) else []

    return {
        "metrics": metrics_payload,
        "confusion_matrix": confusion_matrix,
        "cases": cases,
        "ran_at": ran_at,
        "is_demo": bool(raw.get("is_demo", False)),
    }
