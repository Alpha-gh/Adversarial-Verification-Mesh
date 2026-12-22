"""GitHub REST API reconnaissance client (no cloning, no code execution, token-safe)."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from mesh.ingest.fetcher import FetchError, HttpResponse
from mesh.ingest.github_guard import (
    PrivateRepoError,
    ensure_public_repo,
    parse_github_repo_url,
)
from mesh.ingest.models import (
    ParsedGitHubRepo,
    ReleaseAsset,
    RepoCandidate,
    RepoReconResult,
    RequirementFile,
    ScriptFile,
)
from mesh.ingest.repo_links import find_official_repo, rank_repo_candidates

GITHUB_API_BASE_URL = "https://api.github.com"
DEFAULT_GITHUB_TOKEN_ENV = "GITHUB_TOKEN"
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_USER_AGENT = "mesh-reproducibility-bot/0.1 (academic reproducibility research)"
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_README_BYTES = 512 * 1024
MAX_TREE_ENTRIES = 10_000
MAX_REQUIREMENT_FILES = 5
MAX_REQUIREMENT_FILE_BYTES = 128 * 1024
MAX_SCRIPT_FILES = 5
MAX_SCRIPT_BYTES = 64 * 1024
_README_PY_PATH_RE = re.compile(r"\b([A-Za-z0-9_.\-/]+\.py)\b")

_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_REQUIREMENT_NAME_RE = re.compile(
    r"^(?:requirements[\w.\-]*\.txt|pyproject\.toml|environment[\w.\-]*\.ya?ml|"
    r"setup\.py|setup\.cfg|pipfile(?:\.lock)?|poetry\.lock|uv\.lock|"
    r"conda[\w.\-]*\.ya?ml|dockerfile|makefile)$",
    re.IGNORECASE,
)
_SCRIPT_DIR_PREFIXES = (
    "scripts/",
    "eval/",
    "evaluation/",
    "experiments/",
    "train/",
    "tools/",
    "bin/",
)
_SCRIPT_NAME_RE = re.compile(
    r"^(?:train|eval|evaluate|test|run|reproduce|benchmark|main|demo|infer|inference)"
    r"[\w.\-]*\.(?:py|sh)$",
    re.IGNORECASE,
)

logger = logging.getLogger(__name__)

GitHubGetFn = Callable[[str, Mapping[str, str]], HttpResponse]


class GitHubRateLimitError(FetchError):
    """Raised when the GitHub API responds with HTTP 403 or 429 rate limiting."""


class GitHubAuthError(FetchError):
    """Raised when the GitHub API responds with HTTP 401 unauthorized."""


def _redact(text: str, secret: str) -> str:
    if secret:
        return text.replace(secret, "[REDACTED]")
    return text


def _get_header_ci(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def _default_github_get(
    url: str,
    headers: Mapping[str, str],
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> HttpResponse:
    req = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                msg = f"GitHub API response exceeded limit of {MAX_RESPONSE_BYTES} bytes."
                raise FetchError(msg)
            resp_headers = {k: v for k, v in resp.headers.items()}
            return HttpResponse(
                status_code=int(resp.status),
                body=body,
                content_type=resp.headers.get("Content-Type", ""),
                headers=resp_headers,
            )
    except urllib.error.HTTPError as exc:
        resp_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
        return HttpResponse(
            status_code=int(exc.code),
            body=b"",
            content_type="",
            headers=resp_headers,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        msg = f"GitHub API request failed: {exc}"
        raise FetchError(msg) from exc


def _decode_json_object(body: bytes, *, url: str) -> dict[str, Any]:
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        msg = f"Invalid JSON from GitHub API endpoint {url!r}: {exc}"
        raise FetchError(msg) from exc
    if not isinstance(data, dict):
        msg = f"Expected JSON object from GitHub API endpoint {url!r}."
        raise FetchError(msg)
    return data


def _decode_json_list(body: bytes, *, url: str) -> list[Any]:
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        msg = f"Invalid JSON from GitHub API endpoint {url!r}: {exc}"
        raise FetchError(msg) from exc
    if not isinstance(data, list):
        msg = f"Expected JSON list from GitHub API endpoint {url!r}."
        raise FetchError(msg)
    return data


def _decode_github_base64(payload: Mapping[str, Any], *, max_bytes: int) -> str:
    encoding = str(payload.get("encoding", "")).lower()
    raw_content = payload.get("content")
    if encoding != "base64" or not isinstance(raw_content, str):
        return ""
    try:
        decoded_bytes = base64.b64decode(raw_content, validate=False)
    except (ValueError, TypeError):
        return ""
    if len(decoded_bytes) > max_bytes:
        decoded_bytes = decoded_bytes[:max_bytes]
    return decoded_bytes.decode("utf-8", errors="replace")


def _classify_tree(file_tree: Sequence[str]) -> tuple[list[str], list[str]]:
    req_paths: list[str] = []
    script_paths: list[str] = []
    for path in file_tree:
        posix = PurePosixPath(path)
        name = posix.name
        lower_path = path.lower()
        if _REQUIREMENT_NAME_RE.match(name):
            req_paths.append(path)
        if posix.suffix.lower() in {".py", ".sh"}:
            is_top_level = len(posix.parts) == 1
            in_script_dir = any(lower_path.startswith(prefix) for prefix in _SCRIPT_DIR_PREFIXES)
            matches_name = _SCRIPT_NAME_RE.match(name) is not None
            if (is_top_level or in_script_dir or matches_name) and name != "__init__.py":
                script_paths.append(path)
    return sorted(req_paths), sorted(script_paths)


def _format_rate_limit_message(status_code: int, headers: Mapping[str, str], slug: str) -> str:
    remaining = _get_header_ci(headers, "X-RateLimit-Remaining")
    reset_at = _get_header_ci(headers, "X-RateLimit-Reset")
    retry_after = _get_header_ci(headers, "Retry-After")
    details: list[str] = [f"HTTP {status_code}"]
    if remaining is not None:
        details.append(f"X-RateLimit-Remaining={remaining}")
    if retry_after is not None:
        details.append(f"Retry-After={retry_after}")
    if reset_at is not None:
        details.append(f"X-RateLimit-Reset={reset_at}")
    joined = ", ".join(details)
    return (
        f"GitHub API rate limit or forbidden response for {slug} ({joined}). "
        "Wait before retrying or provide a valid GITHUB_TOKEN environment variable."
    )


class GitHubReconClient:
    """Fetches public repository metadata and structure via the GitHub REST API.

    Never clones repositories or executes code. Treats README and requirement file
    contents strictly as untrusted plain text data. Never logs the auth token.
    """

    def __init__(
        self,
        *,
        token_env_var: str = DEFAULT_GITHUB_TOKEN_ENV,
        http_get: GitHubGetFn | None = None,
        fetch_requirement_contents: bool = True,
        max_requirement_files: int = MAX_REQUIREMENT_FILES,
        max_requirement_bytes: int = MAX_REQUIREMENT_FILE_BYTES,
        fetch_script_contents: bool = False,
        max_script_files: int = MAX_SCRIPT_FILES,
        max_script_bytes: int = MAX_SCRIPT_BYTES,
    ) -> None:
        self._token_env_var = token_env_var
        self._token = os.environ.get(token_env_var, "").strip()
        self._http_get: GitHubGetFn = http_get or _default_github_get
        self._fetch_requirement_contents = fetch_requirement_contents
        self._max_requirement_files = max(0, max_requirement_files)
        self._max_requirement_bytes = max(1, max_requirement_bytes)
        self._include_script_contents = fetch_script_contents
        self._max_script_files = max(0, max_script_files)
        self._max_script_bytes = max(1, max_script_bytes)

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": DEFAULT_USER_AGENT,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _request(self, url: str, *, slug: str) -> HttpResponse:
        headers = self._build_headers()
        try:
            response = self._http_get(url, headers)
        except FetchError as exc:
            safe_msg = _redact(str(exc), self._token)
            logger.warning("GitHub API transport error for %s: %s", slug, safe_msg)
            raise FetchError(safe_msg) from None

        if response.status_code in {403, 429}:
            msg = _redact(
                _format_rate_limit_message(response.status_code, response.headers, slug),
                self._token,
            )
            logger.warning("%s", msg)
            raise GitHubRateLimitError(msg)

        if response.status_code == 401:
            if not self._token:
                msg = (
                    f"GitHub API returned HTTP 401 for {slug} without authentication token. "
                    f"Set {self._token_env_var} if authentication is required."
                )
            else:
                msg = (
                    f"GitHub API returned HTTP 401 for {slug}; "
                    f"the configured {self._token_env_var} was rejected."
                )
            safe_msg = _redact(msg, self._token)
            logger.warning("%s", safe_msg)
            raise GitHubAuthError(safe_msg)

        logger.debug("GitHub API %s -> HTTP %d", slug, response.status_code)
        return response

    def _fetch_commit_sha(self, parsed: ParsedGitHubRepo, default_branch: str) -> str:
        branch_quoted = urllib.parse.quote(default_branch, safe="")
        url = f"{GITHUB_API_BASE_URL}/repos/{parsed.owner}/{parsed.repo}/branches/{branch_quoted}"
        resp = self._request(url, slug=parsed.slug)
        if resp.status_code != 200:
            msg = (
                f"Failed to resolve default branch {default_branch!r} for {parsed.slug} "
                f"(HTTP {resp.status_code})."
            )
            raise FetchError(msg)
        data = _decode_json_object(resp.body, url=url)
        commit_obj = data.get("commit")
        sha = commit_obj.get("sha") if isinstance(commit_obj, dict) else None
        if not isinstance(sha, str) or not _COMMIT_SHA_RE.match(sha):
            msg = f"Invalid or missing commit SHA for {parsed.slug} branch {default_branch!r}."
            raise FetchError(msg)
        return sha

    def _fetch_readme(self, parsed: ParsedGitHubRepo) -> str:
        url = f"{GITHUB_API_BASE_URL}/repos/{parsed.owner}/{parsed.repo}/readme"
        resp = self._request(url, slug=parsed.slug)
        if resp.status_code == 404:
            return ""
        if resp.status_code != 200:
            return ""
        payload = _decode_json_object(resp.body, url=url)
        return _decode_github_base64(payload, max_bytes=MAX_README_BYTES)

    def _fetch_tree(
        self, parsed: ParsedGitHubRepo, commit_sha: str
    ) -> tuple[tuple[str, ...], bool]:
        url = (
            f"{GITHUB_API_BASE_URL}/repos/{parsed.owner}/{parsed.repo}"
            f"/git/trees/{commit_sha}?recursive=1"
        )
        resp = self._request(url, slug=parsed.slug)
        if resp.status_code == 404:
            return (), False
        if resp.status_code != 200:
            return (), False
        payload = _decode_json_object(resp.body, url=url)
        truncated = bool(payload.get("truncated", False))
        entries = payload.get("tree")
        if not isinstance(entries, list):
            return (), truncated
        blobs: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if entry.get("type") != "blob":
                continue
            path = entry.get("path")
            if isinstance(path, str) and path:
                blobs.append(path)
                if len(blobs) >= MAX_TREE_ENTRIES:
                    truncated = True
                    break
        return tuple(blobs), truncated

    def _fetch_requirement_file_content(
        self,
        parsed: ParsedGitHubRepo,
        rel_path: str,
        commit_sha: str,
        *,
        max_bytes: int | None = None,
    ) -> str | None:
        byte_limit = self._max_requirement_bytes if max_bytes is None else max_bytes
        quoted_path = "/".join(
            urllib.parse.quote(part, safe="") for part in PurePosixPath(rel_path).parts
        )
        url = (
            f"{GITHUB_API_BASE_URL}/repos/{parsed.owner}/{parsed.repo}"
            f"/contents/{quoted_path}?ref={commit_sha}"
        )
        resp = self._request(url, slug=parsed.slug)
        if resp.status_code != 200:
            return None
        payload = _decode_json_object(resp.body, url=url)
        size = payload.get("size")
        if isinstance(size, int) and size > byte_limit:
            return None
        text = _decode_github_base64(payload, max_bytes=byte_limit)
        return text or None

    def _fetch_script_contents(
        self,
        parsed: ParsedGitHubRepo,
        commit_sha: str,
        script_paths: Sequence[str],
        readme: str,
    ) -> tuple[ScriptFile, ...]:
        if not self._include_script_contents or self._max_script_files <= 0:
            return ()
        script_set = set(script_paths)
        prioritized: list[str] = []
        for match in _README_PY_PATH_RE.finditer(readme):
            cand = match.group(1).lstrip("./")
            if cand in script_set and cand not in prioritized:
                prioritized.append(cand)
        for rel_path in script_paths:
            if rel_path.endswith(".py") and rel_path not in prioritized:
                prioritized.append(rel_path)

        fetched: list[ScriptFile] = []
        for rel_path in prioritized[: self._max_script_files]:
            content = self._fetch_requirement_file_content(
                parsed, rel_path, commit_sha, max_bytes=self._max_script_bytes
            )
            if content:
                fetched.append(ScriptFile(path=rel_path, content=content))
        return tuple(fetched)

    def _fetch_release_assets(self, parsed: ParsedGitHubRepo) -> tuple[ReleaseAsset, ...]:
        url = f"{GITHUB_API_BASE_URL}/repos/{parsed.owner}/{parsed.repo}/releases?per_page=10"
        resp = self._request(url, slug=parsed.slug)
        if resp.status_code != 200:
            return ()
        releases = _decode_json_list(resp.body, url=url)
        assets: list[ReleaseAsset] = []
        for rel in releases:
            if not isinstance(rel, dict):
                continue
            tag_name = str(rel.get("tag_name", ""))
            raw_assets = rel.get("assets")
            if not isinstance(raw_assets, list):
                continue
            for item in raw_assets:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name", ""))
                download_url = str(item.get("browser_download_url", ""))
                if not name or not download_url:
                    continue
                size_raw = item.get("size", 0)
                size_bytes = int(size_raw) if isinstance(size_raw, int) else 0
                assets.append(
                    ReleaseAsset(
                        tag_name=tag_name,
                        name=name,
                        content_type=str(item.get("content_type", "")),
                        size_bytes=size_bytes,
                        download_url=download_url,
                    )
                )
        return tuple(assets)

    def recon_repo(
        self,
        repo_url: str,
        *,
        candidates: tuple[RepoCandidate, ...] = (),
    ) -> RepoReconResult:
        """Run reconnaissance on an explicit public GitHub repository URL.

        Raises:
            InvalidGitHubRepoError: If ``repo_url`` is malformed or not a ``github.com`` URL.
            GitHubRateLimitError: If GitHub responds with HTTP 403 or 429.
            GitHubAuthError: If GitHub responds with HTTP 401.

        Returns ``RepoReconResult(status="NO_REPO", reason_code="NO_REPO", ...)`` when
        the repository returns 404 or is marked ``private``/``internal``.
        """
        parsed = parse_github_repo_url(repo_url)
        meta_url = f"{GITHUB_API_BASE_URL}/repos/{parsed.owner}/{parsed.repo}"
        meta_resp = self._request(meta_url, slug=parsed.slug)

        if meta_resp.status_code == 404:
            return RepoReconResult(
                status="NO_REPO",
                reason_code="NO_REPO",
                detail=f"GitHub repository {parsed.slug} was not found (HTTP 404).",
                repo=parsed,
                candidates=candidates,
            )

        if meta_resp.status_code != 200:
            msg = f"Unexpected HTTP {meta_resp.status_code} fetching metadata for {parsed.slug}."
            raise FetchError(msg)

        meta = _decode_json_object(meta_resp.body, url=meta_url)
        try:
            ensure_public_repo(meta)
        except PrivateRepoError as exc:
            return RepoReconResult(
                status="NO_REPO",
                reason_code="NO_REPO",
                detail=str(exc),
                repo=parsed,
                candidates=candidates,
            )

        default_branch = str(meta.get("default_branch") or "main")
        commit_sha = self._fetch_commit_sha(parsed, default_branch)
        readme = self._fetch_readme(parsed)
        file_tree, tree_truncated = self._fetch_tree(parsed, commit_sha)
        req_paths, script_paths = _classify_tree(file_tree)

        requirement_files: list[RequirementFile] = []
        warnings: list[str] = []
        if self._fetch_requirement_contents:
            for idx, rel_path in enumerate(req_paths):
                if idx < self._max_requirement_files:
                    content = self._fetch_requirement_file_content(parsed, rel_path, commit_sha)
                    requirement_files.append(RequirementFile(path=rel_path, content=content))
                else:
                    requirement_files.append(RequirementFile(path=rel_path, content=None))
            if len(req_paths) > self._max_requirement_files:
                warnings.append(
                    f"Fetched contents for first {self._max_requirement_files} of "
                    f"{len(req_paths)} requirement files."
                )
        else:
            requirement_files = [RequirementFile(path=p, content=None) for p in req_paths]

        release_assets = self._fetch_release_assets(parsed)
        script_contents = self._fetch_script_contents(parsed, commit_sha, script_paths, readme)

        license_obj = meta.get("license")
        license_spdx = (
            str(license_obj["spdx_id"])
            if isinstance(license_obj, dict) and license_obj.get("spdx_id")
            else None
        )
        stars_raw = meta.get("stargazers_count")
        stars = int(stars_raw) if isinstance(stars_raw, int) else None

        logger.info(
            "GitHub recon succeeded for %s @ %s (%d files, %d scripts, %d assets)",
            parsed.slug,
            commit_sha[:12],
            len(file_tree),
            len(script_paths),
            len(release_assets),
        )

        return RepoReconResult(
            status="OK",
            reason_code=None,
            detail=f"Recon completed for {parsed.slug} at {commit_sha}.",
            repo=parsed,
            default_branch=default_branch,
            commit_sha=commit_sha,
            description=str(meta.get("description") or ""),
            stars=stars,
            license_spdx=license_spdx,
            archived=bool(meta.get("archived", False)),
            readme=readme,
            file_tree=file_tree,
            tree_truncated=tree_truncated,
            requirement_files=tuple(requirement_files),
            script_names=tuple(script_paths),
            release_assets=release_assets,
            script_contents=script_contents,
            candidates=candidates,
            warnings=tuple(warnings),
        )

    def recon_from_paper_text(
        self,
        *,
        abstract: str = "",
        footnotes: Sequence[str] = (),
        body: str = "",
        readme: str = "",
        paper_title: str = "",
        min_score: float = 0.01,
    ) -> RepoReconResult:
        """Find the most likely official repo link in paper text and run recon."""
        candidates = tuple(
            rank_repo_candidates(
                abstract=abstract,
                footnotes=footnotes,
                body=body,
                readme=readme,
                paper_title=paper_title,
            )
        )
        best = find_official_repo(
            abstract=abstract,
            footnotes=footnotes,
            body=body,
            readme=readme,
            paper_title=paper_title,
            min_score=min_score,
        )
        if best is None:
            return RepoReconResult(
                status="NO_REPO",
                reason_code="NO_REPO",
                detail="No official public GitHub repository link found in paper text.",
                candidates=candidates,
            )
        return self.recon_repo(best.repo.canonical_url, candidates=candidates)
