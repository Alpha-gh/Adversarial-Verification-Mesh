# Stage 2 · Sandbox runner · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Content-addressed, immutable host-side dependency and artifact cache for Stage 2.

Security model:
- Host cache entries are stored as integrity-verified compressed tar archives +
  JSON manifests outside container filesystems. Host bind mounts remain strictly
  forbidden; cache hits restore verified archives into fresh per-run ephemeral
  Docker volumes / images via Docker SDK ``put_archive`` and ``commit``.
- Repository code is never imported or executed on the host when computing cache
  keys or reading/writing cache entries.
- Cache archives are never unpacked onto the host filesystem. Archives are
  validated and compressed/decompressed in bounded 64 KiB streaming chunks (with
  a 4 MiB SpooledTemporaryFile cap during restore) and verified via SHA-256
  before restoration.
- Cache keys incorporate schema version, repository source/revision, hashed
  dependency manifests, install plan, Python version, platform, base image +
  base image digest, declared artifacts, and egress allowlist hosts to prevent
  cross-project leakage and stale hits.
- Concurrent readers/writers coordinate via weakref-backed intra-process locks,
  per-key/staging POSIX advisory locks, and atomic directory replacement so
  incomplete writes are never visible as cache hits.
"""

from __future__ import annotations

import contextlib
import errno
import gzip
import hashlib
import io
import json
import os
import platform
import posixpath
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import threading
import time
import weakref
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Literal, cast

from mesh.runner.envdetect import InstallPlan

if sys.platform == "win32":
    import msvcrt

    _WIN32_TRANSIENT_ERRNOS = frozenset({errno.EACCES, errno.EAGAIN, errno.EBUSY})
    _WIN32_TRANSIENT_WINERRORS = frozenset({32, 33})  # SHARING_VIOLATION, LOCK_VIOLATION

    def _is_win32_transient_lock_error(exc: OSError) -> bool:
        winerror = getattr(exc, "winerror", None)
        if winerror is not None:
            return winerror in _WIN32_TRANSIENT_WINERRORS
        return exc.errno in _WIN32_TRANSIENT_ERRNOS

    def _lock_file_blocking(
        handle: IO[bytes],
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        fd = handle.fileno()
        timeout = _LOCK_WAIT_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
        if timeout < 0:
            raise ValueError(f"timeout_seconds must be non-negative, got {timeout}")
        deadline = time.monotonic() + timeout
        while True:
            handle.seek(0)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                if not _is_win32_transient_lock_error(exc):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out waiting for cache file lock after {timeout:.2f}s"
                    ) from exc
                time.sleep(0.02)

    def _try_lock_file_nonblocking(handle: IO[bytes]) -> bool:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError as exc:
            if _is_win32_transient_lock_error(exc):
                return False
            raise

    def _unlock_file(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    _POSIX_CONTENTION_ERRNOS = frozenset(
        {errno.EACCES, errno.EAGAIN, getattr(errno, "EWOULDBLOCK", errno.EAGAIN)}
    )

    def _lock_file_blocking(
        handle: IO[bytes],
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        _ = timeout_seconds
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)

    def _try_lock_file_nonblocking(handle: IO[bytes]) -> bool:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
        except OSError as exc:
            if exc.errno in _POSIX_CONTENTION_ERRNOS:
                return False
            raise

    def _unlock_file(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


CACHE_SCHEMA_VERSION = "1"
DEFAULT_CACHE_MAX_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
DEFAULT_CACHE_MAX_ENTRIES = 32
_STAGING_TTL_SECONDS = 3600.0
_LOCK_WAIT_TIMEOUT_SECONDS = 300.0
_MAX_TAR_STREAM_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB safety cap
_STREAM_CHUNK_BYTES = 65_536
_RESTORE_SPOOL_BYTES = 4 * 1024 * 1024  # 4 MiB in-RAM threshold before spilling to unlinked tmp

_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
_REQUIREMENTS_RE = re.compile(r"^requirements.*\.txt$", re.IGNORECASE)
_DEP_MANIFEST_NAMES: frozenset[str] = frozenset(
    {
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "environment.yml",
        "environment.yaml",
        "uv.lock",
        "poetry.lock",
        "pipfile",
        "pipfile.lock",
        "conda-lock.yml",
    }
)
_ALLOWED_VENV_ABS_SYMLINKS: frozenset[str] = frozenset(
    {
        "/usr/local/bin/python",
        "/usr/local/bin/python3",
        "/usr/local/bin/python3.10",
        "/usr/local/bin/python3.11",
        "/usr/local/bin/python3.12",
    }
)

_PROCESS_LOCKS_GUARD = threading.Lock()
_PROCESS_LOCKS: weakref.WeakValueDictionary[Path, threading.Lock] = weakref.WeakValueDictionary()


class CacheError(Exception):
    """Base error raised for dependency cache failures."""


class CacheCorruptionError(CacheError):
    """Raised when a cached entry fails integrity or safety validation."""


@dataclass(frozen=True)
class CacheKeyInputs:
    """Canonical inputs committed into a content-addressed dependency cache key."""

    cache_schema_version: str
    repo_source: str
    repo_revision: str
    dependency_files: tuple[tuple[str, str], ...]
    install_strategy: str
    dependencies: tuple[str, ...]
    install_commands: tuple[tuple[str, ...], ...]
    python_version: str
    platform_tag: str
    base_image: str
    base_image_digest: str
    artifacts: tuple[tuple[str, str, str | None], ...]
    allowlist_hosts: tuple[str, ...]
    added_dependencies: tuple[str, ...] = ()

    def to_canonical_dict(self) -> dict[str, Any]:
        """Serialize deterministically for JSON hashing and metadata inspection."""
        data: dict[str, Any] = {
            "cache_schema_version": self.cache_schema_version,
            "repo_source": self.repo_source,
            "repo_revision": self.repo_revision,
            "dependency_files": [[path, digest] for path, digest in self.dependency_files],
            "install_strategy": self.install_strategy,
            "dependencies": list(self.dependencies),
            "install_commands": [list(cmd) for cmd in self.install_commands],
            "python_version": self.python_version,
            "platform_tag": self.platform_tag,
            "base_image": self.base_image,
            "base_image_digest": self.base_image_digest,
            "artifacts": [[url, relpath, sha256] for url, relpath, sha256 in self.artifacts],
            "allowlist_hosts": list(self.allowlist_hosts),
        }
        if self.added_dependencies:
            data["added_dependencies"] = list(self.added_dependencies)
        return data


@dataclass(frozen=True)
class CacheEntry:
    """Integrity-verified immutable cache entry with bounded-memory stream openers."""

    key: str
    entry_dir: Path
    metadata: dict[str, Any]
    pip_freeze: tuple[str, ...]
    artifact_hashes: dict[str, str]
    artifact_manifest: dict[str, Any]
    venv_tar_gz_path: Path
    cache_tar_gz_path: Path | None

    @contextlib.contextmanager
    def open_venv_tar(self) -> Iterator[IO[bytes]]:
        """Verify checksums and stream normalized uncompressed venv tar via bounded spool."""
        expected_gz = str(self.metadata["venv_tar_gz_sha256"])
        expected_raw = str(self.metadata["venv_tar_sha256"])
        with _open_verified_gzip_spool(
            self.venv_tar_gz_path,
            expected_gz_sha=expected_gz,
            expected_raw_sha=expected_raw,
        ) as stream:
            yield stream

    @contextlib.contextmanager
    def open_cache_tar(self) -> Iterator[IO[bytes] | None]:
        """Verify checksums and stream normalized uncompressed cache tar via bounded spool."""
        if self.cache_tar_gz_path is None:
            yield None
            return
        expected_gz = str(self.metadata["cache_tar_gz_sha256"])
        expected_raw = str(self.metadata["cache_tar_sha256"])
        with _open_verified_gzip_spool(
            self.cache_tar_gz_path,
            expected_gz_sha=expected_gz,
            expected_raw_sha=expected_raw,
        ) as stream:
            yield stream


@dataclass(frozen=True)
class CachePruneStats:
    """Summary of evicted or removed entries during cache maintenance."""

    evicted_entries: tuple[str, ...]
    freed_bytes: int
    remaining_entries: int
    remaining_bytes: int


class _HashingWriter:
    """Binary stream wrapper hashing all written bytes and enforcing a size cap."""

    def __init__(self, target: IO[bytes], *, max_bytes: int = _MAX_TAR_STREAM_BYTES) -> None:
        self._target: IO[bytes] = target
        self._max_bytes = max_bytes
        self.hasher = hashlib.sha256()
        self.bytes_written = 0

    def write(self, data: bytes | bytearray | memoryview) -> int:
        mv = memoryview(data)
        self.bytes_written += len(mv)
        if self.bytes_written > self._max_bytes:
            raise CacheCorruptionError(
                f"Archive size {self.bytes_written} exceeds limit {self._max_bytes}"
            )
        self.hasher.update(mv)
        written = self._target.write(data)
        return len(mv) if written is None else int(written)

    def tell(self) -> int:
        return self.bytes_written

    def flush(self) -> None:
        flush_fn = getattr(self._target, "flush", None)
        if callable(flush_fn):
            flush_fn()

    def writable(self) -> bool:
        return True


class _HashingReader:
    """Binary stream wrapper hashing all read bytes and enforcing a size cap."""

    def __init__(self, source: IO[bytes], *, max_bytes: int = _MAX_TAR_STREAM_BYTES) -> None:
        self._source: IO[bytes] = source
        self._max_bytes = max_bytes
        self.hasher = hashlib.sha256()
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        chunk = bytes(self._source.read(size))
        if chunk:
            self.bytes_read += len(chunk)
            if self.bytes_read > self._max_bytes:
                raise CacheCorruptionError(
                    f"Archive size {self.bytes_read} exceeds limit {self._max_bytes}"
                )
            self.hasher.update(chunk)
        return chunk

    def readable(self) -> bool:
        return True


@contextlib.contextmanager
def _open_verified_gzip_spool(
    gz_path: Path,
    *,
    expected_gz_sha: str,
    expected_raw_sha: str,
) -> Iterator[IO[bytes]]:
    if not gz_path.is_file() or gz_path.is_symlink():
        raise CacheCorruptionError(f"Missing or invalid cache archive: {gz_path}")
    with tempfile.SpooledTemporaryFile(max_size=_RESTORE_SPOOL_BYTES, mode="w+b") as spool:
        with gz_path.open("rb") as disk_fh:
            gz_reader = _HashingReader(disk_fh)
            try:
                with gzip.GzipFile(fileobj=cast(IO[bytes], gz_reader), mode="rb") as gz:
                    raw_hasher = hashlib.sha256()
                    raw_total = 0
                    while True:
                        chunk = gz.read(_STREAM_CHUNK_BYTES)
                        if not chunk:
                            break
                        raw_total += len(chunk)
                        if raw_total > _MAX_TAR_STREAM_BYTES:
                            raise CacheCorruptionError(
                                f"Archive size {raw_total} exceeds limit {_MAX_TAR_STREAM_BYTES}"
                            )
                        raw_hasher.update(chunk)
                        spool.write(chunk)
                while gz_reader.read(_STREAM_CHUNK_BYTES):
                    pass
            except CacheCorruptionError:
                raise
            except (OSError, EOFError, ValueError) as exc:
                raise CacheCorruptionError(f"Failed to decompress {gz_path.name}: {exc}") from exc

        if gz_reader.hasher.hexdigest() != expected_gz_sha:
            raise CacheCorruptionError(f"{gz_path.name} SHA-256 checksum mismatch")
        if raw_hasher.hexdigest() != expected_raw_sha:
            raise CacheCorruptionError(f"Uncompressed {gz_path.name} tar SHA-256 mismatch")
        spool.seek(0)
        yield spool


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_cache_key(key: str) -> str:
    if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
        raise CacheError(f"Invalid cache key format: {key!r}")
    return key


def _get_process_lock(lock_path: Path) -> threading.Lock:
    resolved = lock_path.resolve()
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(resolved)
        if lock is None:
            lock = threading.Lock()
            _PROCESS_LOCKS[resolved] = lock
        return lock


@contextlib.contextmanager
def _advisory_lock(lock_path: Path) -> Iterator[None]:
    """Acquire a weakref-tracked intra-process threading lock plus an OS file lock."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    tlock = _get_process_lock(lock_path)
    with tlock, lock_path.open("a+b") as handle:
        _lock_file_blocking(handle)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                _unlock_file(handle)


def _iter_safe_repo_files(repo_dir: Path) -> list[tuple[str, Path]]:
    root = repo_dir.resolve()
    items: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        filenames.sort()
        rel_dir = Path(dirpath).relative_to(root)
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            rel = (rel_dir / name).as_posix() if rel_dir != Path(".") else name
            items.append((rel, path))
    items.sort(key=lambda pair: pair[0])
    return items


def _sha256_file_streaming(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def hash_dependency_files(repo_dir: Path) -> tuple[tuple[str, str], ...]:
    """Compute SHA-256 digests of dependency manifests and lockfiles in repo_dir."""
    root = repo_dir.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository directory does not exist: {root}")
    hashes: list[tuple[str, str]] = []
    for rel, path in _iter_safe_repo_files(root):
        leaf = Path(rel).name
        is_root_manifest = "/" not in rel and (
            leaf.lower() in _DEP_MANIFEST_NAMES or bool(_REQUIREMENTS_RE.fullmatch(leaf))
        )
        if (
            is_root_manifest
            or leaf.lower()
            in {
                "pyproject.toml",
                "setup.py",
                "setup.cfg",
                "uv.lock",
                "poetry.lock",
                "pipfile.lock",
                "environment.yml",
                "environment.yaml",
            }
            or bool(_REQUIREMENTS_RE.fullmatch(leaf))
        ):
            hashes.append((rel, _sha256_file_streaming(path)))
    hashes.sort(key=lambda pair: pair[0])
    return tuple(hashes)


def compute_static_tree_digest(repo_dir: Path) -> str:
    """Compute a deterministic static SHA-256 tree digest of repo files without executing code."""
    hasher = hashlib.sha256()
    for rel, path in _iter_safe_repo_files(repo_dir):
        size = path.stat().st_size
        header = f"{rel}\0{size}\0".encode()
        hasher.update(header)
        hasher.update(bytes.fromhex(_sha256_file_streaming(path)))
    return f"tree:{hasher.hexdigest()}"


def default_platform_tag(*, image_os: str | None = None, image_arch: str | None = None) -> str:
    """Build a canonical OS/architecture platform identifier."""
    os_name = (image_os or platform.system() or "unknown").strip().lower()
    arch_raw = (image_arch or platform.machine() or "unknown").strip().lower()
    arch_aliases = {"x86_64": "amd64", "aarch64": "arm64"}
    arch = arch_aliases.get(arch_raw, arch_raw)
    return f"{os_name}/{arch}"


def compute_cache_key(
    *,
    repo_dir: Path,
    install_plan: InstallPlan,
    base_image: str,
    base_image_digest: str,
    artifacts: Sequence[tuple[str, str, str | None]] = (),
    allowlist_hosts: Sequence[str] = (),
    repo_revision: str | None = None,
    repo_source: str | None = None,
    platform_tag: str | None = None,
) -> tuple[str, CacheKeyInputs]:
    """Compute the canonical SHA-256 cache key and structured inputs."""
    resolved_revision = (
        repo_revision.strip().lower()
        if isinstance(repo_revision, str) and repo_revision.strip()
        else compute_static_tree_digest(repo_dir)
    )
    normalized_source = (
        repo_source.strip() if isinstance(repo_source, str) and repo_source.strip() else "local"
    )
    dep_hashes = hash_dependency_files(repo_dir)
    py_ver = install_plan.python_version or "unknown"
    plat = platform_tag or default_platform_tag()
    sorted_artifacts = tuple(
        sorted((url, relpath, sha.lower() if sha else None) for url, relpath, sha in artifacts)
    )
    normalized_hosts = tuple(sorted({h.strip().lower() for h in allowlist_hosts if h.strip()}))

    normalized_added = tuple(
        sorted({dep.strip() for dep in install_plan.added_dependencies if dep.strip()})
    )

    inputs = CacheKeyInputs(
        cache_schema_version=CACHE_SCHEMA_VERSION,
        repo_source=normalized_source,
        repo_revision=resolved_revision,
        dependency_files=dep_hashes,
        install_strategy=install_plan.strategy,
        dependencies=tuple(install_plan.dependencies),
        install_commands=tuple(tuple(cmd) for cmd in install_plan.install_commands),
        python_version=py_ver,
        platform_tag=plat,
        base_image=base_image,
        base_image_digest=base_image_digest,
        artifacts=sorted_artifacts,
        allowlist_hosts=normalized_hosts,
        added_dependencies=normalized_added,
    )
    canonical_json = json.dumps(
        inputs.to_canonical_dict(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return _sha256_bytes(canonical_json), inputs


def _normalize_tar_member_name(name: str, *, strip_prefix: str | None = None) -> str | None:
    cleaned = name.replace("\\", "/").strip()
    if not cleaned:
        raise CacheCorruptionError("Empty tar member path")
    if cleaned.startswith("/"):
        raise CacheCorruptionError(f"Absolute path forbidden in cache archive: {name!r}")
    parts = [p for p in cleaned.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise CacheCorruptionError(f"Path traversal forbidden in cache archive: {name!r}")
    if strip_prefix and parts and parts[0] == strip_prefix:
        parts = parts[1:]
    if not parts:
        return None
    norm = posixpath.normpath("/".join(parts))
    if norm == "." or norm.startswith("../") or norm == "..":
        return None
    return norm


def _is_safe_venv_symlink(rel_path: str, linkname: str) -> bool:
    if not linkname:
        return False
    if linkname.startswith("/"):
        return linkname in _ALLOWED_VENV_ABS_SYMLINKS
    parent = posixpath.dirname(rel_path)
    joined = (
        posixpath.normpath(posixpath.join(parent, linkname))
        if parent
        else posixpath.normpath(linkname)
    )
    return joined != ".." and not joined.startswith("../") and not joined.startswith("/")


def _validate_tar_member(
    member: tarfile.TarInfo,
    *,
    kind: Literal["venv", "cache"],
    strip_prefix: str | None = None,
) -> str | None:
    if member.ischr() or member.isblk() or member.isfifo() or member.isdev():
        raise CacheCorruptionError(
            f"Device or FIFO node forbidden in {kind} archive: {member.name!r}"
        )
    if member.islnk():
        raise CacheCorruptionError(f"Hardlinks are forbidden in {kind} archive: {member.name!r}")
    if member.mode & 0o6000:
        raise CacheCorruptionError(
            f"Setuid/setgid mode bits forbidden in {kind} archive: {member.name!r}"
        )

    rel_name = _normalize_tar_member_name(member.name, strip_prefix=strip_prefix)
    if rel_name is None:
        return None

    if member.issym():
        if kind == "cache":
            raise CacheCorruptionError(f"Symlinks are forbidden in cache archive: {member.name!r}")
        if not _is_safe_venv_symlink(rel_name, member.linkname):
            raise CacheCorruptionError(
                f"Unsafe symlink in venv archive: {rel_name!r} -> {member.linkname!r}"
            )
    return rel_name


def _copy_and_hash_stream(
    src: IO[bytes] | None,
    *,
    size: int,
    dst: tarfile.TarFile,
    info: tarfile.TarInfo,
    compute_digest: bool,
) -> str | None:
    if src is None or size == 0:
        dst.addfile(info, io.BytesIO(b""))
        return _sha256_bytes(b"") if compute_digest else None

    if not compute_digest:
        dst.addfile(info, src)
        return None

    # Hash regular /cache artifact payloads in 64 KiB chunks without buffering whole files in RAM.
    hasher = hashlib.sha256()
    with tempfile.SpooledTemporaryFile(max_size=_RESTORE_SPOOL_BYTES, mode="w+b") as spool:
        remaining = size
        while True:
            to_read = _STREAM_CHUNK_BYTES if remaining < 0 else min(_STREAM_CHUNK_BYTES, remaining)
            if to_read == 0:
                break
            chunk = src.read(to_read)
            if not chunk:
                break
            hasher.update(chunk)
            spool.write(chunk)
            if remaining > 0:
                remaining -= len(chunk)
        spool.seek(0)
        dst.addfile(info, spool)
    return hasher.hexdigest()


def _drain_stream(reader: _HashingReader) -> None:
    while reader.read(_STREAM_CHUNK_BYTES):
        pass


def stream_validate_and_compress_tar(
    src_stream: IO[bytes],
    dst_gz_path: Path,
    *,
    kind: Literal["venv", "cache"],
    strip_prefix: str | None = None,
) -> tuple[str, str, int, dict[str, str]]:
    """Validate tar members in a single bounded-memory pass and write normalized gzip output.

    Returns ``(gz_sha256, raw_sha256, gz_size_bytes, cache_file_sha256s)``.
    For ``kind == "venv"``, ``cache_file_sha256s`` is empty to avoid unnecessary hashing work.
    Never extracts tar members onto the host filesystem.
    """
    file_hashes: dict[str, str] = {}
    src_reader = _HashingReader(src_stream)

    try:
        with (
            dst_gz_path.open("wb") as disk_fh,
            tarfile.open(fileobj=cast(IO[bytes], src_reader), mode="r|*") as src_tf,
        ):
            gz_writer = _HashingWriter(disk_fh)
            with gzip.GzipFile(
                fileobj=cast(IO[bytes], gz_writer),
                mode="wb",
                compresslevel=6,
                mtime=0,
            ) as gz_fh:
                raw_writer = _HashingWriter(cast(IO[bytes], gz_fh))
                with tarfile.open(fileobj=cast(IO[bytes], raw_writer), mode="w") as dst_tf:
                    for member in src_tf:
                        rel_name = _validate_tar_member(
                            member,
                            kind=kind,
                            strip_prefix=strip_prefix,
                        )
                        if rel_name is None:
                            continue

                        new_info = tarfile.TarInfo(name=rel_name)
                        new_info.type = member.type
                        new_info.mode = member.mode & 0o777
                        new_info.uid = member.uid
                        new_info.gid = member.gid
                        new_info.uname = member.uname or "sandbox"
                        new_info.gname = member.gname or "sandbox"
                        new_info.mtime = 0
                        new_info.linkname = member.linkname if member.issym() else ""

                        if member.isreg():
                            new_info.size = member.size
                            extracted = src_tf.extractfile(member)
                            digest = _copy_and_hash_stream(
                                extracted,
                                size=member.size,
                                dst=dst_tf,
                                info=new_info,
                                compute_digest=(kind == "cache"),
                            )
                            if digest is not None:
                                file_hashes[rel_name] = digest
                        elif member.isdir() or member.issym():
                            new_info.size = 0
                            dst_tf.addfile(new_info)
                        else:
                            raise CacheCorruptionError(
                                f"Unsupported tar entry type {member.type!r} in {kind} archive"
                            )
                raw_writer.flush()
            gz_writer.flush()
        _drain_stream(src_reader)
    except CacheCorruptionError:
        raise
    except (tarfile.TarError, EOFError, OSError, ValueError) as exc:
        raise CacheCorruptionError(f"Invalid {kind} tar stream: {exc}") from exc

    return (
        gz_writer.hasher.hexdigest(),
        raw_writer.hasher.hexdigest(),
        gz_writer.bytes_written,
        file_hashes,
    )


def _verify_compressed_tar_streaming(
    gz_path: Path,
    *,
    kind: Literal["venv", "cache"],
    expected_gz_sha: str,
    expected_raw_sha: str,
) -> dict[str, str]:
    """Stream-verify gzipped tar SHA-256 checksums, member safety, and file hashes in O(1) RAM."""
    if not gz_path.is_file() or gz_path.is_symlink():
        raise CacheCorruptionError(f"Missing or invalid {gz_path.name}")

    file_hashes: dict[str, str] = {}
    with gz_path.open("rb") as disk_fh:
        gz_reader = _HashingReader(disk_fh)
        try:
            with gzip.GzipFile(fileobj=cast(IO[bytes], gz_reader), mode="rb") as gz_fh:
                raw_reader = _HashingReader(cast(IO[bytes], gz_fh))
                with tarfile.open(fileobj=cast(IO[bytes], raw_reader), mode="r|") as tf:
                    for member in tf:
                        rel_name = _validate_tar_member(member, kind=kind)
                        if rel_name is None:
                            continue
                        if member.isreg() and kind == "cache":
                            extracted = tf.extractfile(member)
                            hasher = hashlib.sha256()
                            if extracted is not None:
                                while True:
                                    chunk = extracted.read(_STREAM_CHUNK_BYTES)
                                    if not chunk:
                                        break
                                    hasher.update(chunk)
                            file_hashes[rel_name] = hasher.hexdigest()
                        elif not (member.isreg() or member.isdir() or member.issym()):
                            raise CacheCorruptionError(
                                f"Unsupported tar entry type {member.type!r} in {kind} archive"
                            )
                _drain_stream(raw_reader)
            _drain_stream(gz_reader)
        except CacheCorruptionError:
            raise
        except (tarfile.TarError, EOFError, OSError, ValueError) as exc:
            raise CacheCorruptionError(f"Invalid {kind} tar stream: {exc}") from exc

    if gz_reader.hasher.hexdigest() != expected_gz_sha:
        raise CacheCorruptionError(f"{gz_path.name} SHA-256 checksum mismatch")
    if raw_reader.hasher.hexdigest() != expected_raw_sha:
        raise CacheCorruptionError(f"Uncompressed {kind} tar SHA-256 mismatch")
    return file_hashes


def normalize_and_validate_tar(
    raw_tar_bytes: bytes,
    *,
    kind: Literal["venv", "cache"],
    strip_prefix: str | None = None,
) -> tuple[bytes, dict[str, str]]:
    """Validate tar bytes and return normalized tar bytes + per-file SHA-256 digests."""
    if len(raw_tar_bytes) > _MAX_TAR_STREAM_BYTES:
        raise CacheCorruptionError(
            f"Archive size {len(raw_tar_bytes)} exceeds limit {_MAX_TAR_STREAM_BYTES}"
        )
    out_buf = io.BytesIO()
    file_hashes: dict[str, str] = {}

    try:
        with (
            tarfile.open(fileobj=io.BytesIO(raw_tar_bytes), mode="r:*") as src_tf,
            tarfile.open(fileobj=out_buf, mode="w") as dst_tf,
        ):
            for member in src_tf:
                rel_name = _validate_tar_member(member, kind=kind, strip_prefix=strip_prefix)
                if rel_name is None:
                    continue

                new_info = tarfile.TarInfo(name=rel_name)
                new_info.type = member.type
                new_info.mode = member.mode & 0o777
                new_info.uid = member.uid
                new_info.gid = member.gid
                new_info.uname = member.uname or "sandbox"
                new_info.gname = member.gname or "sandbox"
                new_info.mtime = 0
                new_info.linkname = member.linkname if member.issym() else ""

                if member.isreg():
                    new_info.size = member.size
                    extracted = src_tf.extractfile(member)
                    digest = _copy_and_hash_stream(
                        extracted,
                        size=member.size,
                        dst=dst_tf,
                        info=new_info,
                        compute_digest=True,
                    )
                    if digest is not None:
                        file_hashes[rel_name] = digest
                elif member.isdir() or member.issym():
                    new_info.size = 0
                    dst_tf.addfile(new_info)
                else:
                    raise CacheCorruptionError(
                        f"Unsupported tar entry type {member.type!r} in {kind} archive"
                    )
    except CacheCorruptionError:
        raise
    except (tarfile.TarError, EOFError, OSError, ValueError) as exc:
        raise CacheCorruptionError(f"Invalid {kind} tar stream: {exc}") from exc

    return out_buf.getvalue(), file_hashes


def _chmod_writable_tree(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if path.is_symlink():
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
        return
    if path.is_file():
        with contextlib.suppress(OSError):
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        return
    for root, dirs, files in os.walk(path, topdown=False, followlinks=False):
        root_path = Path(root)
        for fname in files:
            with contextlib.suppress(OSError):
                os.chmod(root_path / fname, stat.S_IRUSR | stat.S_IWUSR)
        for dname in dirs:
            with contextlib.suppress(OSError):
                os.chmod(root_path / dname, stat.S_IRWXU)
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IRWXU)


def _remove_entry_tree(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    _chmod_writable_tree(path)
    if path.is_symlink() or path.is_file():
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
    else:
        shutil.rmtree(path, ignore_errors=True)


def _entry_size_bytes(entry_dir: Path) -> int:
    total = 0
    try:
        children = list(entry_dir.iterdir())
    except OSError:
        return 0
    for child in children:
        with contextlib.suppress(OSError):
            if child.is_file() and not child.is_symlink():
                total += child.stat().st_size
    return total


class DependencyCache:
    """Thread-safe, process-safe, integrity-verified immutable Stage 2 cache."""

    def __init__(
        self,
        cache_dir: Path | str,
        *,
        max_bytes: int = DEFAULT_CACHE_MAX_BYTES,
        max_entries: int = DEFAULT_CACHE_MAX_ENTRIES,
    ) -> None:
        if max_bytes <= 0:
            raise ValueError(f"max_bytes must be positive, got {max_bytes}")
        if max_entries <= 0:
            raise ValueError(f"max_entries must be positive, got {max_entries}")
        self.root = Path(cache_dir).expanduser().resolve()
        self.entries_dir = self.root / "entries"
        self.staging_dir = self.root / "staging"
        self.locks_dir = self.root / "locks"
        self.access_dir = self.root / "access"
        self.max_bytes = max_bytes
        self.max_entries = max_entries

    def _entry_dir(self, key: str) -> Path:
        return self.entries_dir / _validate_cache_key(key)

    def _key_lock_path(self, key: str) -> Path:
        return self.locks_dir / f"{_validate_cache_key(key)}.lock"

    def _access_path(self, key: str) -> Path:
        return self.access_dir / f"{_validate_cache_key(key)}.ts"

    def _prune_lock_path(self) -> Path:
        return self.locks_dir / ".prune.lock"

    def _staging_lock_path(self, stage_name: str) -> Path:
        return self.locks_dir / f"stage-{stage_name}.lock"

    def _is_staging_dir_locked(self, stage_name: str) -> bool:
        lock_path = self._staging_lock_path(stage_name)
        tlock = _get_process_lock(lock_path)
        if not tlock.acquire(blocking=False):
            return True
        try:
            try:
                handle = lock_path.open("r+b")
            except FileNotFoundError:
                return False
            except OSError:
                # Fail closed on unexpected open/permission errors so active staging
                # directories are never deleted mistakenly during prune or clear.
                return True
            with handle:
                try:
                    if not _try_lock_file_nonblocking(handle):
                        return True
                except OSError:
                    return True
                with contextlib.suppress(OSError):
                    _unlock_file(handle)
                return False
        finally:
            tlock.release()

    def _touch_access(self, key: str) -> None:
        ap = self._access_path(key)
        ap.parent.mkdir(parents=True, exist_ok=True)
        now = time.time()
        tmp = ap.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
        tmp.write_text(f"{now:.6f}\n", encoding="utf-8")
        os.replace(tmp, ap)

    def _read_access_time(self, key: str, entry_dir: Path) -> float:
        ap = self._access_path(key)
        if ap.is_file():
            with contextlib.suppress(OSError, ValueError):
                return float(ap.read_text(encoding="utf-8").strip())
        with contextlib.suppress(OSError):
            return entry_dir.stat().st_mtime
        return 0.0

    def _cleanup_stale_staging(self) -> None:
        if not self.staging_dir.is_dir():
            return
        cutoff = time.time() - _STAGING_TTL_SECONDS
        for child in list(self.staging_dir.iterdir()):
            with contextlib.suppress(OSError):
                if child.stat().st_mtime < cutoff and not self._is_staging_dir_locked(child.name):
                    _remove_entry_tree(child)
                    self._staging_lock_path(child.name).unlink(missing_ok=True)

    def _load_and_verify_locked(
        self,
        key: str,
        *,
        expected_inputs: CacheKeyInputs | None = None,
    ) -> CacheEntry:
        entry_dir = self._entry_dir(key)
        if not entry_dir.is_dir():
            raise FileNotFoundError(f"Cache entry not found: {key}")

        meta_path = entry_dir / "meta.json"
        venv_gz_path = entry_dir / "venv.tar.gz"
        if not meta_path.is_file() or meta_path.is_symlink():
            raise CacheCorruptionError("Missing or invalid cache meta.json")
        if not venv_gz_path.is_file() or venv_gz_path.is_symlink():
            raise CacheCorruptionError("Missing or invalid venv.tar.gz")

        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CacheCorruptionError(f"Unreadable cache meta.json: {exc}") from exc

        if not isinstance(meta, dict):
            raise CacheCorruptionError("Cache meta.json must be a JSON object")
        if meta.get("key") != key:
            raise CacheCorruptionError("Cache meta.json key mismatch")
        if meta.get("cache_schema_version") != CACHE_SCHEMA_VERSION:
            raise CacheCorruptionError("Cache schema version mismatch")
        if (
            expected_inputs is not None
            and meta.get("inputs") != expected_inputs.to_canonical_dict()
        ):
            raise CacheCorruptionError("Cache inputs mismatch detected")

        expected_venv_gz_sha = meta.get("venv_tar_gz_sha256")
        expected_venv_raw_sha = meta.get("venv_tar_sha256")
        if not isinstance(expected_venv_gz_sha, str) or not isinstance(expected_venv_raw_sha, str):
            raise CacheCorruptionError("Missing venv archive checksums in cache metadata")

        _verify_compressed_tar_streaming(
            venv_gz_path,
            kind="venv",
            expected_gz_sha=expected_venv_gz_sha,
            expected_raw_sha=expected_venv_raw_sha,
        )

        raw_manifest = meta.get("artifact_manifest")
        artifact_manifest = raw_manifest if isinstance(raw_manifest, dict) else {}
        has_cache_archive = bool(meta.get("has_cache_archive"))
        cache_gz_path: Path | None = None

        if has_cache_archive:
            candidate_cache = entry_dir / "cache.tar.gz"
            expected_cache_gz_sha = meta.get("cache_tar_gz_sha256")
            expected_cache_raw_sha = meta.get("cache_tar_sha256")
            if not isinstance(expected_cache_gz_sha, str) or not isinstance(
                expected_cache_raw_sha, str
            ):
                raise CacheCorruptionError("Missing cache archive checksums in cache metadata")

            cache_file_hashes = _verify_compressed_tar_streaming(
                candidate_cache,
                kind="cache",
                expected_gz_sha=expected_cache_gz_sha,
                expected_raw_sha=expected_cache_raw_sha,
            )
            for rel, item in artifact_manifest.items():
                if not isinstance(item, dict) or "sha256" not in item:
                    raise CacheCorruptionError(f"Invalid manifest entry for {rel!r}")
                if rel not in cache_file_hashes:
                    raise CacheCorruptionError(f"Cached artifact missing from archive: {rel!r}")
                if cache_file_hashes[rel] != str(item["sha256"]).lower():
                    raise CacheCorruptionError(f"Cached artifact SHA-256 mismatch: {rel!r}")
            cache_gz_path = candidate_cache
        elif artifact_manifest:
            raise CacheCorruptionError("Artifact manifest non-empty without cache archive")

        raw_pip_freeze = meta.get("pip_freeze")
        if not isinstance(raw_pip_freeze, list) or not all(
            isinstance(x, str) for x in raw_pip_freeze
        ):
            raise CacheCorruptionError("Invalid pip_freeze list in cache metadata")

        artifact_hashes: dict[str, str] = {
            str(rel): str(entry["sha256"])
            for rel, entry in artifact_manifest.items()
            if isinstance(entry, dict) and "sha256" in entry
        }

        return CacheEntry(
            key=key,
            entry_dir=entry_dir,
            metadata=meta,
            pip_freeze=tuple(raw_pip_freeze),
            artifact_hashes=artifact_hashes,
            artifact_manifest=dict(artifact_manifest),
            venv_tar_gz_path=venv_gz_path,
            cache_tar_gz_path=cache_gz_path,
        )

    def lookup(
        self,
        key: str,
        *,
        expected_inputs: CacheKeyInputs | None = None,
    ) -> CacheEntry | None:
        """Return a verified CacheEntry or None on miss/corruption/incompleteness."""
        validated_key = _validate_cache_key(key)
        entry_dir = self._entry_dir(validated_key)
        if not self.root.exists():
            return None

        with _advisory_lock(self._key_lock_path(validated_key)):
            if not entry_dir.exists():
                return None
            try:
                entry = self._load_and_verify_locked(
                    validated_key,
                    expected_inputs=expected_inputs,
                )
            except (FileNotFoundError, CacheCorruptionError, OSError):
                _remove_entry_tree(entry_dir)
                self._access_path(validated_key).unlink(missing_ok=True)
                return None
            with contextlib.suppress(OSError):
                self._touch_access(validated_key)
            return entry

    def store(
        self,
        key: str,
        key_inputs: CacheKeyInputs,
        *,
        raw_venv_tar: bytes | IO[bytes],
        raw_cache_tar: bytes | IO[bytes] | None,
        pip_freeze: Sequence[str],
        artifact_manifest: dict[str, Any],
    ) -> bool:
        """Validate, stream-compress, atomically publish an entry, and enforce bounds."""
        validated_key = _validate_cache_key(key)
        self.root.mkdir(parents=True, exist_ok=True)
        self.entries_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        self.access_dir.mkdir(parents=True, exist_ok=True)

        rand_hex = os.urandom(4).hex()
        stage_name = f".tmp-{validated_key[:12]}-{os.getpid()}-{threading.get_ident()}-{rand_hex}"
        stage_path = self.staging_dir / stage_name
        stage_lock = self._staging_lock_path(stage_name)

        venv_stream: IO[bytes] = (
            io.BytesIO(raw_venv_tar)
            if isinstance(raw_venv_tar, (bytes, bytearray))
            else raw_venv_tar
        )
        cache_stream: IO[bytes] | None
        if raw_cache_tar is None:
            cache_stream = None
        elif isinstance(raw_cache_tar, (bytes, bytearray)):
            cache_stream = io.BytesIO(raw_cache_tar)
        else:
            cache_stream = raw_cache_tar

        if cache_stream is None and artifact_manifest:
            raise CacheCorruptionError("Artifact manifest non-empty without cache archive")

        with _advisory_lock(stage_lock):
            stage_path.mkdir(parents=True, exist_ok=False)
            try:
                venv_gz_file = stage_path / "venv.tar.gz"
                venv_gz_sha, venv_raw_sha, venv_gz_size, _ = stream_validate_and_compress_tar(
                    venv_stream,
                    venv_gz_file,
                    kind="venv",
                    strip_prefix="venv",
                )
                os.chmod(venv_gz_file, 0o444)

                cache_gz_sha: str | None = None
                cache_raw_sha: str | None = None
                total_entry_bytes = venv_gz_size

                if cache_stream is not None:
                    cache_gz_file = stage_path / "cache.tar.gz"
                    (
                        cache_gz_sha,
                        cache_raw_sha,
                        cache_gz_size,
                        cache_file_hashes,
                    ) = stream_validate_and_compress_tar(
                        cache_stream,
                        cache_gz_file,
                        kind="cache",
                        strip_prefix="cache",
                    )
                    for rel, item in artifact_manifest.items():
                        if not isinstance(item, dict) or "sha256" not in item:
                            raise CacheCorruptionError(f"Invalid manifest entry for {rel!r}")
                        if rel not in cache_file_hashes:
                            raise CacheCorruptionError(
                                f"Refusing to cache incomplete artifact archive missing {rel!r}"
                            )
                        if cache_file_hashes[rel] != str(item["sha256"]).lower():
                            raise CacheCorruptionError(
                                f"Artifact digest mismatch before cache store: {rel!r}"
                            )
                    os.chmod(cache_gz_file, 0o444)
                    total_entry_bytes += cache_gz_size

                meta_payload: dict[str, Any] = {
                    "cache_schema_version": CACHE_SCHEMA_VERSION,
                    "key": validated_key,
                    "created_at": _utc_now_iso(),
                    "inputs": key_inputs.to_canonical_dict(),
                    "pip_freeze": [str(line) for line in pip_freeze],
                    "artifact_manifest": dict(artifact_manifest),
                    "has_cache_archive": cache_stream is not None,
                    "venv_tar_gz_sha256": venv_gz_sha,
                    "venv_tar_sha256": venv_raw_sha,
                    "cache_tar_gz_sha256": cache_gz_sha,
                    "cache_tar_sha256": cache_raw_sha,
                }
                meta_bytes = (
                    json.dumps(meta_payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
                ).encode("utf-8")
                meta_file = stage_path / "meta.json"
                meta_file.write_bytes(meta_bytes)
                os.chmod(meta_file, 0o444)
                total_entry_bytes += len(meta_bytes)

                if total_entry_bytes > self.max_bytes:
                    return False

                entry_dir = self._entry_dir(validated_key)
                with _advisory_lock(self._key_lock_path(validated_key)):
                    if entry_dir.exists():
                        try:
                            self._load_and_verify_locked(
                                validated_key,
                                expected_inputs=key_inputs,
                            )
                            self._touch_access(validated_key)
                            return True
                        except (FileNotFoundError, CacheCorruptionError, OSError):
                            _remove_entry_tree(entry_dir)
                    os.replace(stage_path, entry_dir)
                    self._touch_access(validated_key)
            finally:
                _remove_entry_tree(stage_path)
        with contextlib.suppress(OSError):
            stage_lock.unlink(missing_ok=True)

        self.prune(protected_keys={validated_key})
        return True

    def invalidate(self, key: str) -> bool:
        """Delete a single cached entry safely under its key lock."""
        validated_key = _validate_cache_key(key)
        entry_dir = self._entry_dir(validated_key)
        with _advisory_lock(self._key_lock_path(validated_key)):
            existed = entry_dir.exists() or entry_dir.is_symlink()
            _remove_entry_tree(entry_dir)
            self._access_path(validated_key).unlink(missing_ok=True)
            return existed

    def clear(self) -> int:
        """Remove all committed cache entries and unlocked staging dirs cleanly."""
        if not self.entries_dir.is_dir() and not self.staging_dir.is_dir():
            return 0
        removed = 0
        with _advisory_lock(self._prune_lock_path()):
            if self.entries_dir.is_dir():
                for child in list(self.entries_dir.iterdir()):
                    if _KEY_RE.fullmatch(child.name):
                        with _advisory_lock(self._key_lock_path(child.name)):
                            _remove_entry_tree(child)
                            self._access_path(child.name).unlink(missing_ok=True)
                            removed += 1
                    else:
                        _remove_entry_tree(child)
            if self.staging_dir.is_dir():
                for tmp in list(self.staging_dir.iterdir()):
                    if not self._is_staging_dir_locked(tmp.name):
                        _remove_entry_tree(tmp)
                        with contextlib.suppress(OSError):
                            self._staging_lock_path(tmp.name).unlink(missing_ok=True)
        return removed

    def prune(self, *, protected_keys: set[str] | None = None) -> CachePruneStats:
        """Enforce max_entries and max_bytes via LRU eviction across valid entries."""
        if not self.entries_dir.is_dir():
            return CachePruneStats(
                evicted_entries=(),
                freed_bytes=0,
                remaining_entries=0,
                remaining_bytes=0,
            )

        protected = set(protected_keys or ())
        with _advisory_lock(self._prune_lock_path()):
            self._cleanup_stale_staging()
            records: list[tuple[float, str, int, Path]] = []
            for child in sorted(self.entries_dir.iterdir()):
                if not child.is_dir() or not _KEY_RE.fullmatch(child.name):
                    _remove_entry_tree(child)
                    continue
                size = _entry_size_bytes(child)
                atime = self._read_access_time(child.name, child)
                records.append((atime, child.name, size, child))

            total_bytes = sum(r[2] for r in records)
            remaining = len(records)
            evicted: list[str] = []
            freed = 0

            # Oldest access timestamp first; protected entries sort last.
            candidates = sorted(records, key=lambda r: (r[1] in protected, r[0], r[1]))
            for _atime, key, size, child in candidates:
                if remaining <= self.max_entries and total_bytes <= self.max_bytes:
                    break
                if key in protected:
                    continue
                with _advisory_lock(self._key_lock_path(key)):
                    _remove_entry_tree(child)
                    self._access_path(key).unlink(missing_ok=True)
                evicted.append(key)
                freed += size
                total_bytes -= size
                remaining -= 1

            return CachePruneStats(
                evicted_entries=tuple(evicted),
                freed_bytes=freed,
                remaining_entries=max(0, remaining),
                remaining_bytes=max(0, total_bytes),
            )
