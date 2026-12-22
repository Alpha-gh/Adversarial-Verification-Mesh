# Stage 2 · Sandbox runner · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Safe shallow git checkout pinned to an immutable commit SHA."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_GITHUB_PATH_RE = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_SCP_REMOTE_RE = re.compile(r"^[^/\s]+@[^/\s:]+:.+$")

DEFAULT_MAX_SIZE_BYTES = 500 * 1024 * 1024  # 500 MiB
DEFAULT_TIMEOUT_SECONDS = 120.0


class CheckoutError(Exception):
    """Base error raised for safe checkout failures."""


class InvalidRepoUrlError(CheckoutError):
    """Raised when the repository source or commit SHA is invalid or disallowed."""


class RepoNotFoundError(CheckoutError):
    """Raised when the repository or commit SHA cannot be found."""


class ShaMismatchError(CheckoutError):
    """Raised when the checked-out HEAD SHA does not match the pinned SHA."""


class RepoTooLargeError(CheckoutError):
    """Raised when the repository exceeds the configured byte size limit."""


class CheckoutTimeoutError(CheckoutError):
    """Raised when a git checkout operation exceeds the timeout."""


@dataclass(frozen=True)
class CheckoutResult:
    """Result metadata returned after a verified safe checkout."""

    repo_dir: Path
    commit_sha: str
    source: str
    size_bytes: int
    submodules_enabled: bool


def _validate_sha(commit_sha: str) -> str:
    if not isinstance(commit_sha, str) or not _SHA_RE.fullmatch(commit_sha):
        raise InvalidRepoUrlError(f"commit_sha must be a 40-character hex SHA, got {commit_sha!r}")
    return commit_sha.lower()


def _validate_github_https_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise InvalidRepoUrlError(
            f"Only https://github.com URLs are allowed for remote clones, got {url!r}"
        )
    if parsed.username is not None or parsed.password is not None:
        raise InvalidRepoUrlError("Credentials in repository URLs are not allowed")
    if parsed.port is not None:
        raise InvalidRepoUrlError("Custom ports in repository URLs are not allowed")
    if parsed.hostname is None or parsed.hostname.lower() != "github.com":
        raise InvalidRepoUrlError(f"Only github.com remote repositories are allowed, got {url!r}")
    if parsed.query or parsed.fragment:
        raise InvalidRepoUrlError("Query strings and fragments are not allowed in URLs")

    match = _GITHUB_PATH_RE.fullmatch(parsed.path)
    if not match:
        raise InvalidRepoUrlError(
            f"URL must point to https://github.com/<owner>/<repo>, got {url!r}"
        )
    owner, repo = match.group(1), match.group(2)
    if owner in {".", ".."} or repo in {".", ".."}:
        raise InvalidRepoUrlError(f"Invalid GitHub owner or repo name in {url!r}")
    return f"https://github.com/{owner}/{repo}.git"


def _resolve_source(source: str | Path, *, allow_local: bool) -> tuple[str, bool]:
    """Validate source and return (clone_url, is_local)."""
    if isinstance(source, Path):
        if not allow_local:
            raise InvalidRepoUrlError("Local repository paths are disabled")
        return _resolve_local_repo(source), True

    if not isinstance(source, str) or not source.strip():
        raise InvalidRepoUrlError("Repository source must be a non-empty string or Path")
    if source.startswith("-"):
        raise InvalidRepoUrlError("Repository source cannot start with '-'")

    if "://" in source or _SCP_REMOTE_RE.fullmatch(source):
        return _validate_github_https_url(source), False

    if not allow_local:
        raise InvalidRepoUrlError("Local repository paths are disabled")
    return _resolve_local_repo(Path(source)), True


def _resolve_local_repo(path: Path) -> str:
    resolved = path.expanduser().resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise RepoNotFoundError(f"Local repository path not found: {resolved}")
    if not ((resolved / ".git").exists() or (resolved / "HEAD").exists()):
        raise RepoNotFoundError(f"Path is not a git repository: {resolved}")
    return resolved.as_uri()


def _dir_size_bytes(root: Path) -> int:
    """Compute total regular-file bytes under root without following symlinks."""
    total = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
        except FileNotFoundError:
            continue
    return total


def _git_env(*, is_local: bool) -> dict[str, str]:
    allowed_env = {
        "PATH",
        "HOME",
        "TMPDIR",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
    env = {key: val for key, val in os.environ.items() if key in allowed_env}
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_ALLOW_PROTOCOL"] = "file" if is_local else "https"
    return env


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    is_local: bool,
    allow_submodules: bool,
    deadline: float,
) -> subprocess.CompletedProcess[str]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CheckoutTimeoutError("Git checkout timed out")

    protocol_flags = (
        ["-c", "protocol.file.allow=always"]
        if is_local
        else ["-c", "protocol.file.allow=never", "-c", "protocol.https.allow=always"]
    )
    cmd = [
        "git",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "filter.lfs.smudge=",
        "-c",
        "filter.lfs.process=",
        "-c",
        "filter.lfs.clean=",
        "-c",
        "filter.lfs.required=false",
        "-c",
        "core.symlinks=false",
        "-c",
        f"submodule.recurse={'true' if allow_submodules else 'false'}",
        "-c",
        "protocol.allow=never",
        *protocol_flags,
        *args,
    ]
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            env=_git_env(is_local=is_local),
            capture_output=True,
            text=True,
            timeout=remaining,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CheckoutTimeoutError("Git command timed out") from exc


def _check_tree_size(
    dest: Path,
    *,
    is_local: bool,
    allow_submodules: bool,
    max_size_bytes: int,
    deadline: float,
) -> None:
    git_dir_bytes = _dir_size_bytes(dest / ".git")
    if git_dir_bytes > max_size_bytes:
        raise RepoTooLargeError(
            f"Repository .git objects ({git_dir_bytes} bytes) exceed limit ({max_size_bytes} bytes)"
        )

    proc = _run_git(
        ["ls-tree", "-r", "-l", "--full-tree", "FETCH_HEAD"],
        cwd=dest,
        is_local=is_local,
        allow_submodules=allow_submodules,
        deadline=deadline,
    )
    if proc.returncode != 0:
        raise CheckoutError(f"Failed to inspect fetched tree: {proc.stderr.strip()}")

    blob_bytes = 0
    for line in proc.stdout.splitlines():
        # Format: "<mode> <type> <sha> <size>\t<path>"
        header = line.split("\t", 1)[0]
        parts = header.split()
        if len(parts) >= 4 and parts[1] == "blob" and parts[3].isdigit():
            blob_bytes += int(parts[3])

    if git_dir_bytes + blob_bytes > max_size_bytes:
        total_estimate = git_dir_bytes + blob_bytes
        raise RepoTooLargeError(
            f"Repository size estimate ({total_estimate} bytes) "
            f"exceeds limit ({max_size_bytes} bytes)"
        )


def _validate_submodule_urls(
    dest: Path,
    *,
    is_local: bool,
    allow_local: bool,
    allow_submodules: bool,
    deadline: float,
) -> None:
    gitmodules = dest / ".gitmodules"
    if not gitmodules.is_file():
        return

    proc = _run_git(
        ["config", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.url$"],
        cwd=dest,
        is_local=is_local,
        allow_submodules=allow_submodules,
        deadline=deadline,
    )
    if proc.returncode not in (0, 1):
        raise CheckoutError(f"Failed to read .gitmodules: {proc.stderr.strip()}")

    for line in proc.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            sub_url = parts[1].strip()
            _resolve_source(sub_url, allow_local=allow_local and is_local)


def _make_writable_and_retry(func: Callable[[str], Any], err_path: str) -> None:
    """Clear read-only permissions (e.g. Windows .git packfiles) and retry removal."""
    try:
        if not os.path.islink(err_path):
            os.chmod(err_path, stat.S_IRWXU)
        func(err_path)
    except OSError:
        pass


def _rmtree_kwargs() -> dict[str, Any]:
    """Return Python-version-compatible rmtree error-handler kwargs."""
    if sys.version_info >= (3, 12):

        def _on_exc(func: Callable[[str], Any], err_path: str, _exc: BaseException) -> None:
            _make_writable_and_retry(func, err_path)

        return {"onexc": _on_exc}

    def _on_error(func: Callable[[str], Any], err_path: str, _exc_info: Any) -> None:
        _make_writable_and_retry(func, err_path)

    return {"onerror": _on_error}


def force_rmtree(path: Path) -> None:
    """Best-effort recursive removal clearing read-only attributes without following symlinks."""
    if not path.exists() and not path.is_symlink():
        return
    try:
        if path.is_symlink() or not path.is_dir():
            if not path.is_symlink():
                with contextlib.suppress(OSError):
                    os.chmod(path, stat.S_IRWXU)
            path.unlink(missing_ok=True)
            return
        shutil.rmtree(path, **_rmtree_kwargs())
    except OSError:
        pass


def _cleanup_dest(dest: Path, *, created_dest: bool) -> None:
    if created_dest:
        force_rmtree(dest)
        return
    if dest.exists():
        for child in dest.iterdir():
            if child.is_dir() and not child.is_symlink():
                force_rmtree(child)
            else:
                if not child.is_symlink():
                    with contextlib.suppress(OSError):
                        os.chmod(child, stat.S_IRWXU)
                with contextlib.suppress(OSError):
                    child.unlink(missing_ok=True)


def checkout_repo(
    source: str | Path,
    commit_sha: str,
    dest_dir: str | Path,
    *,
    max_size_bytes: int = DEFAULT_MAX_SIZE_BYTES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    allow_submodules: bool = False,
    allow_local: bool = True,
) -> CheckoutResult:
    """Safely shallow-clone a repo at a pinned commit SHA and verify HEAD matches."""
    if max_size_bytes <= 0:
        raise ValueError("max_size_bytes must be positive")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")

    expected_sha = _validate_sha(commit_sha)
    clone_url, is_local = _resolve_source(source, allow_local=allow_local)

    dest = Path(dest_dir).expanduser().resolve()
    created_dest = not dest.exists()
    if dest.exists():
        if not dest.is_dir():
            raise CheckoutError(f"Destination exists and is not a directory: {dest}")
        if any(dest.iterdir()):
            raise CheckoutError(f"Destination directory is not empty: {dest}")
    else:
        dest.mkdir(parents=True, exist_ok=True)

    deadline = time.monotonic() + timeout_seconds
    try:
        init_proc = _run_git(
            ["init", "--quiet"],
            cwd=dest,
            is_local=is_local,
            allow_submodules=allow_submodules,
            deadline=deadline,
        )
        if init_proc.returncode != 0:
            raise CheckoutError(f"git init failed: {init_proc.stderr.strip()}")

        remote_proc = _run_git(
            ["remote", "add", "origin", "--", clone_url],
            cwd=dest,
            is_local=is_local,
            allow_submodules=allow_submodules,
            deadline=deadline,
        )
        if remote_proc.returncode != 0:
            raise CheckoutError(f"git remote add failed: {remote_proc.stderr.strip()}")

        fetch_proc = _run_git(
            ["fetch", "--depth=1", "--no-tags", "origin", expected_sha],
            cwd=dest,
            is_local=is_local,
            allow_submodules=allow_submodules,
            deadline=deadline,
        )
        if fetch_proc.returncode != 0:
            stderr = fetch_proc.stderr.strip()
            raise RepoNotFoundError(f"Failed to fetch {expected_sha} from {source}: {stderr}")

        _check_tree_size(
            dest,
            is_local=is_local,
            allow_submodules=allow_submodules,
            max_size_bytes=max_size_bytes,
            deadline=deadline,
        )

        co_proc = _run_git(
            ["checkout", "--detach", "--quiet", "FETCH_HEAD"],
            cwd=dest,
            is_local=is_local,
            allow_submodules=allow_submodules,
            deadline=deadline,
        )
        if co_proc.returncode != 0:
            raise CheckoutError(f"git checkout failed: {co_proc.stderr.strip()}")

        verify_proc = _run_git(
            ["rev-parse", "--verify", "HEAD^{commit}"],
            cwd=dest,
            is_local=is_local,
            allow_submodules=allow_submodules,
            deadline=deadline,
        )
        if verify_proc.returncode != 0:
            raise CheckoutError(f"Failed to verify checked-out HEAD: {verify_proc.stderr.strip()}")
        actual_sha = verify_proc.stdout.strip().lower()
        if actual_sha != expected_sha:
            raise ShaMismatchError(
                f"Checked-out SHA {actual_sha!r} does not match expected {expected_sha!r}"
            )

        if allow_submodules and (dest / ".gitmodules").is_file():
            _validate_submodule_urls(
                dest,
                is_local=is_local,
                allow_local=allow_local,
                allow_submodules=allow_submodules,
                deadline=deadline,
            )
            sub_proc = _run_git(
                ["submodule", "update", "--init", "--recursive", "--depth", "1"],
                cwd=dest,
                is_local=is_local,
                allow_submodules=True,
                deadline=deadline,
            )
            if sub_proc.returncode != 0:
                raise CheckoutError(f"git submodule update failed: {sub_proc.stderr.strip()}")

        total_bytes = _dir_size_bytes(dest)
        if total_bytes > max_size_bytes:
            raise RepoTooLargeError(
                f"Checked-out repository ({total_bytes} bytes) "
                f"exceeds limit ({max_size_bytes} bytes)"
            )

        return CheckoutResult(
            repo_dir=dest,
            commit_sha=actual_sha,
            source=str(source),
            size_bytes=total_bytes,
            submodules_enabled=allow_submodules,
        )
    except Exception:
        _cleanup_dest(dest, created_dest=created_dest)
        raise
