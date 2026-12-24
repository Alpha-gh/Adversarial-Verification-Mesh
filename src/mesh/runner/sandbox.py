# Stage 2 · Sandbox runner · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Two-phase Docker sandbox runner for Stage 2 claim execution."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Literal
from urllib.parse import unquote, urlsplit

import docker
import requests
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from docker.types import Mount

from .cache import (
    DEFAULT_CACHE_MAX_BYTES,
    DEFAULT_CACHE_MAX_ENTRIES,
    CacheCorruptionError,
    CacheError,
    DependencyCache,
    compute_cache_key,
    default_platform_tag,
)
from .envdetect import SUPPORTED_PYTHON_VERSIONS, InstallPlan, detect_env

SANDBOX_UID = 10001
SANDBOX_GID = 10001
SANDBOX_USER = "10001:10001"

BASE_IMAGE_MAP: dict[str, str] = {
    "3.10": "mesh/sandbox-py310:latest",
    "3.11": "mesh/sandbox-py311:latest",
    "3.12": "mesh/sandbox-py312:latest",
}
EGRESS_PROXY_IMAGE = "mesh/egress-proxy:latest"

DEFAULT_TIMEOUT_SECONDS = 600.0
DEFAULT_PHASE_A_TIMEOUT_SECONDS = 300.0
DEFAULT_STREAM_DRAIN_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_OUTPUT_BYTES = 10 * 1024 * 1024
DEFAULT_PIDS_LIMIT = 256
DEFAULT_MEMORY_LIMIT = 4 * 1024 * 1024 * 1024
DEFAULT_NANO_CPUS = 2_000_000_000
DEFAULT_TMPFS_SIZE = "512m"
DEFAULT_SEED = 42
DEFAULT_CUBLAS_WORKSPACE_CONFIG = ":4096:8"

EGRESS_ALLOWLIST_EXACT_HOSTS: tuple[str, ...] = (
    "pypi.org",
    "files.pythonhosted.org",
    "huggingface.co",
    "hf.co",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "codeload.github.com",
)

EGRESS_ALLOWLIST_SUFFIXES: tuple[str, ...] = (
    ".pypi.org",
    ".pythonhosted.org",
    ".huggingface.co",
    ".hf.co",
    ".xethub.hf.co",
)

EGRESS_ALLOWLIST_DOMAINS: tuple[str, ...] = (
    *EGRESS_ALLOWLIST_EXACT_HOSTS,
    *EGRESS_ALLOWLIST_SUFFIXES,
)

_FORBIDDEN_SOCKET_MARKERS: tuple[str, ...] = (
    "docker.sock",
    "podman.sock",
    "containerd.sock",
)
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_GITHUB_RELEASE_PATH_RE = re.compile(
    r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:releases/download|archive)/.+$"
)


class SandboxError(Exception):
    """Base error raised by the Stage 2 sandbox runner."""


class ConfigValidationError(SandboxError):
    """Raised when a container or network configuration violates sandbox policy."""


class UnsupportedEnvironmentError(SandboxError):
    """Raised when the repository environment cannot be mapped to a supported image."""


class DisallowedArtifactUrlError(SandboxError):
    """Raised when a declared artifact URL is not permitted by the egress allowlist."""


class PhaseAFailedError(SandboxError):
    """Raised when Phase A dependency setup or artifact prefetching fails."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int = 1,
        timed_out: bool = False,
        output_limit_exceeded: bool = False,
        wall_time_seconds: float = 0.0,
        peak_memory_bytes: int | None = None,
        stdout_path: Path | None = None,
        stderr_path: Path | None = None,
        install_plan: InstallPlan | None = None,
    ) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.timed_out = timed_out
        self.output_limit_exceeded = output_limit_exceeded
        self.wall_time_seconds = wall_time_seconds
        self.peak_memory_bytes = peak_memory_bytes
        self.stdout_path = stdout_path
        self.stderr_path = stderr_path
        self.install_plan = install_plan


@dataclass(frozen=True)
class MountSpec:
    """Inspectable container mount specification."""

    target: str
    source: str
    mount_type: Literal["volume", "bind"] = "volume"
    read_only: bool = True

    def to_docker_mount(self) -> Mount:
        """Convert this specification to a Docker SDK Mount object."""
        return Mount(
            target=self.target,
            source=self.source,
            type=self.mount_type,
            read_only=self.read_only,
        )


@dataclass(frozen=True)
class ResourceLimits:
    """Compute and process limits enforced on sandbox containers."""

    pids_limit: int = DEFAULT_PIDS_LIMIT
    mem_limit: int | str = DEFAULT_MEMORY_LIMIT
    memswap_limit: int | str = DEFAULT_MEMORY_LIMIT
    nano_cpus: int = DEFAULT_NANO_CPUS


@dataclass(frozen=True)
class NetworkSpec:
    """Docker internal egress network and allowlist proxy specification for Phase A."""

    name: str
    proxy_container_name: str
    driver: str = "bridge"
    internal: bool = True
    proxy_image: str = EGRESS_PROXY_IMAGE
    proxy_port: int = 3128
    external_network: str = "bridge"
    allowlist_domains: tuple[str, ...] = EGRESS_ALLOWLIST_DOMAINS

    @property
    def proxy_url(self) -> str:
        """HTTP/HTTPS proxy URL reachable from inside the internal network."""
        return f"http://{self.proxy_container_name}:{self.proxy_port}"


@dataclass(frozen=True)
class ArtifactSpec:
    """Declared external artifact to prefetch into the cache volume during Phase A."""

    url: str
    filename: str | None = None
    sha256: str | None = None
    subdir: str = ""


@dataclass(frozen=True)
class ContainerConfig:
    """Plain, inspectable container configuration prior to Docker SDK invocation."""

    name: str
    image: str
    command: tuple[str, ...]
    working_dir: str = "/repo"
    user: str = SANDBOX_USER
    network_mode: str = "none"
    read_only: bool = True
    tmpfs: dict[str, str] = field(default_factory=dict)
    cap_drop: tuple[str, ...] = ("ALL",)
    security_opt: tuple[str, ...] = ("no-new-privileges:true",)
    mounts: tuple[MountSpec, ...] = ()
    environment: dict[str, str] = field(default_factory=dict)
    resources: ResourceLimits = field(default_factory=ResourceLimits)
    labels: dict[str, str] = field(default_factory=dict)
    tty: bool = False
    stdin_open: bool = False
    auto_remove: bool = False

    def to_docker_kwargs(self) -> dict[str, Any]:
        """Serialize into keyword arguments for Docker client.containers.create."""
        return {
            "name": self.name,
            "image": self.image,
            "command": list(self.command),
            "working_dir": self.working_dir,
            "user": self.user,
            "network_mode": self.network_mode,
            "read_only": self.read_only,
            "tmpfs": dict(self.tmpfs),
            "cap_drop": list(self.cap_drop),
            "security_opt": list(self.security_opt),
            "mounts": [m.to_docker_mount() for m in self.mounts],
            "environment": dict(self.environment),
            "pids_limit": self.resources.pids_limit,
            "mem_limit": self.resources.mem_limit,
            "memswap_limit": self.resources.memswap_limit,
            "nano_cpus": self.resources.nano_cpus,
            "labels": dict(self.labels),
            "tty": self.tty,
            "stdin_open": self.stdin_open,
            "auto_remove": self.auto_remove,
        }


@dataclass(frozen=True)
class SandboxConfig:
    """Host-side runner options for executing a claim in the two-phase sandbox."""

    runs_root: Path = Path("runs")
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    phase_a_timeout_seconds: float = DEFAULT_PHASE_A_TIMEOUT_SECONDS
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES
    resources: ResourceLimits = field(default_factory=ResourceLimits)
    tmpfs_size: str = DEFAULT_TMPFS_SIZE
    seed: int = DEFAULT_SEED
    cublas_workspace_config: str = DEFAULT_CUBLAS_WORKSPACE_CONFIG
    base_images: dict[str, str] = field(default_factory=lambda: dict(BASE_IMAGE_MAP))
    proxy_image: str = EGRESS_PROXY_IMAGE
    external_network: str = "bridge"
    extra_env: dict[str, str] = field(default_factory=dict)
    cache_dir: Path | None = None
    allowlist_hosts: tuple[str, ...] = EGRESS_ALLOWLIST_DOMAINS
    cache_enabled: bool = True
    cache_max_bytes: int = DEFAULT_CACHE_MAX_BYTES
    cache_max_entries: int = DEFAULT_CACHE_MAX_ENTRIES


@dataclass(frozen=True)
class SandboxPlan:
    """Full inspectable two-phase execution plan before any container is started."""

    run_id: str
    job_id: str
    claim: str
    attempt: int
    install_plan: InstallPlan
    egress_network: NetworkSpec
    repo_volume: str
    cache_volume: str
    output_volume: str
    phase_a_config: ContainerConfig
    phase_b_image_tag: str
    phase_b_config: ContainerConfig
    timeout_seconds: float
    phase_a_timeout_seconds: float
    max_output_bytes: int
    artifacts: tuple[ArtifactSpec, ...]
    run_dir: Path


@dataclass(frozen=True)
class SandboxResult:
    """Collected outcome, log paths, hashes, and resource metrics for a sandbox run."""

    job_id: str
    claim: str
    attempt: int
    exit_code: int
    timed_out: bool
    output_limit_exceeded: bool
    failure_reason: str | None
    wall_time_seconds: float
    phase_a_wall_time_seconds: float
    peak_memory_bytes: int | None
    stdout_path: Path
    stderr_path: Path
    phase_a_stdout_path: Path
    phase_a_stderr_path: Path
    status_path: Path
    pip_freeze_path: Path
    artifact_hashes_path: Path
    stdout_bytes: int
    stderr_bytes: int
    stdout_truncated: bool
    stderr_truncated: bool
    pip_freeze: tuple[str, ...]
    artifact_hashes: dict[str, str]
    install_plan: InstallPlan
    plan: SandboxPlan
    image_digest: str | None = None
    oom_killed: bool = False
    cache_hit: bool = False
    cache_key: str | None = None


def _validate_segment(value: str, label: str) -> str:
    if not isinstance(value, str) or not value or value in {".", ".."}:
        raise ConfigValidationError(f"{label} must be a valid path segment, got {value!r}")
    if not _SEGMENT_RE.fullmatch(value):
        raise ConfigValidationError(f"{label} contains disallowed characters: {value!r}")
    return value


def _sanitize_docker_slug(value: str, max_len: int = 36) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-")
    return (cleaned or "run")[:max_len]


def is_allowlisted_url(
    url: str,
    *,
    allowlist_domains: Sequence[str] | None = None,
) -> bool:
    """Return True if url is an HTTPS URL targeting an allowlisted egress host."""
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.port not in (None, 443):
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    domains = EGRESS_ALLOWLIST_DOMAINS if allowlist_domains is None else tuple(allowlist_domains)
    exact_hosts = {d.lower() for d in domains if d and not d.startswith(".")}
    suffixes = tuple(d.lower() for d in domains if d.startswith("."))
    if host == "github.com":
        return "github.com" in exact_hosts and bool(_GITHUB_RELEASE_PATH_RE.fullmatch(parsed.path))
    if host in exact_hosts:
        return True
    return any(host.endswith(suffix) and len(host) > len(suffix) for suffix in suffixes)


def validate_artifact_spec(
    spec: ArtifactSpec,
    *,
    allowlist_domains: Sequence[str] | None = None,
) -> tuple[str, str]:
    """Validate an ArtifactSpec and return (normalized_url, safe_cache_relpath)."""
    if not is_allowlisted_url(spec.url, allowlist_domains=allowlist_domains):
        raise DisallowedArtifactUrlError(
            f"Artifact URL is not permitted by the egress allowlist: {spec.url!r}"
        )
    if spec.sha256 is not None and not _SHA256_RE.fullmatch(spec.sha256):
        raise ConfigValidationError(
            f"Artifact sha256 must be a 64-character hex digest, got {spec.sha256!r}"
        )

    parsed = urlsplit(spec.url)
    raw_name = spec.filename
    if raw_name is None:
        leaf = unquote(parsed.path.rsplit("/", 1)[-1])
        raw_name = leaf
    filename = _validate_segment(raw_name, "artifact filename")

    if spec.subdir:
        parts = [
            _validate_segment(part, "artifact subdir") for part in spec.subdir.split("/") if part
        ]
        if not parts:
            raise ConfigValidationError(f"Invalid artifact subdir: {spec.subdir!r}")
        relpath = "/".join([*parts, filename])
    else:
        relpath = filename
    return spec.url, relpath


def _is_root_user(user: str) -> bool:
    cleaned = user.strip().lower()
    if not cleaned:
        return True
    uid_part = cleaned.split(":", 1)[0]
    return uid_part in {"0", "root"}


def _validate_mounts_common(mounts: Sequence[MountSpec]) -> None:
    for mount in mounts:
        src_lower = mount.source.lower()
        tgt_lower = mount.target.lower()
        for marker in _FORBIDDEN_SOCKET_MARKERS:
            if marker in src_lower or marker in tgt_lower:
                raise ConfigValidationError(
                    f"Forbidden container runtime socket mount detected: {mount!r}"
                )
        if mount.mount_type != "volume":
            raise ConfigValidationError(
                f"Only named Docker volumes are allowed, got {mount.mount_type!r} "
                f"for {mount.source!r}"
            )
        if mount.source.startswith(("/", "~", ".")) or "\\" in mount.source or ":" in mount.source:
            raise ConfigValidationError(
                f"Host path mounts are forbidden in sandbox containers: {mount.source!r}"
            )


def validate_container_config(
    config: ContainerConfig,
    *,
    phase: Literal["phase_a", "phase_b"],
    expected_egress_network: NetworkSpec | None = None,
) -> None:
    """Validate security, resource, network, and mount constraints for a container config."""
    if not config.command:
        raise ConfigValidationError("Container command cannot be empty")
    if _is_root_user(config.user):
        raise ConfigValidationError(f"Container must run as a non-root user, got {config.user!r}")
    if "ALL" not in config.cap_drop:
        raise ConfigValidationError("Container must drop ALL capabilities")
    if "no-new-privileges:true" not in config.security_opt:
        raise ConfigValidationError("Container must set no-new-privileges:true")
    if config.resources.pids_limit <= 0:
        raise ConfigValidationError("pids_limit must be positive")
    if not config.resources.mem_limit:
        raise ConfigValidationError("mem_limit must be set")
    if config.resources.nano_cpus <= 0:
        raise ConfigValidationError("nano_cpus must be positive")
    _validate_mounts_common(config.mounts)

    by_target = {m.target: m for m in config.mounts}
    if len(by_target) != len(config.mounts):
        raise ConfigValidationError("Duplicate mount target in container config")

    if phase == "phase_a":
        if expected_egress_network is None:
            raise ConfigValidationError("Phase A requires an egress NetworkSpec")
        if not expected_egress_network.internal:
            raise ConfigValidationError("Phase A egress network must have internal=True")
        if config.network_mode != expected_egress_network.name:
            raise ConfigValidationError(
                f"Phase A must attach to internal network {expected_egress_network.name!r}, "
                f"got {config.network_mode!r}"
            )
        expected_targets = {"/repo": True, "/cache": False}
        if {k: v.read_only for k, v in by_target.items()} != expected_targets:
            raise ConfigValidationError(
                f"Phase A mounts must be exactly /repo (ro) and /cache (rw), got {by_target!r}"
            )
        return

    # Phase B strict isolation checks
    if config.network_mode != "none":
        raise ConfigValidationError(
            f"Phase B network_mode must be 'none', got {config.network_mode!r}"
        )
    if not config.read_only:
        raise ConfigValidationError("Phase B root filesystem must be read_only=True")
    if "/tmp" not in config.tmpfs:
        raise ConfigValidationError("Phase B must provide a /tmp tmpfs scratch mount")
    expected_phase_b_mounts = {"/repo": True, "/cache": True, "/output": False}
    if {k: v.read_only for k, v in by_target.items()} != expected_phase_b_mounts:
        raise ConfigValidationError(
            f"Phase B must mount only /repo (ro), /cache (ro), and /output (rw); got {by_target!r}"
        )
    for required_env in ("SEED", "PYTHONHASHSEED", "CUBLAS_WORKSPACE_CONFIG"):
        if not config.environment.get(required_env):
            raise ConfigValidationError(f"Phase B missing required env var {required_env!r}")


def _build_phase_a_script(
    install_plan: InstallPlan,
    artifacts: Sequence[ArtifactSpec],
) -> str:
    artifact_entries = []
    for spec in artifacts:
        url, relpath = validate_artifact_spec(spec)
        artifact_entries.append({"url": url, "relpath": relpath, "sha256": spec.sha256})
    payload_dict: dict[str, Any] = {
        "strategy": install_plan.strategy,
        "dependencies": list(install_plan.dependencies),
        "artifacts": artifact_entries,
    }
    if install_plan.added_dependencies:
        payload_dict["added_dependencies"] = list(install_plan.added_dependencies)
    payload = json.dumps(payload_dict)
    added_deps_block = (
        """
added_deps = PAYLOAD.get('added_dependencies') or []
if added_deps:
    import re as _re

    def _norm_pkg(name):
        return _re.sub(r'[-_.]+', '-', name).lower().strip()

    def _freeze_map():
        out = None
        for cmd in (['uv', 'pip', 'freeze', '--python', VENV_PY], [VENV_PY, '-m', 'pip', 'freeze']):
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if proc.returncode == 0:
                    out = proc.stdout
                    break
            except FileNotFoundError:
                continue
        if out is None:
            raise SystemExit(1)
        mapping = {}
        for raw_line in out.splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#') or '==' not in line:
                continue
            pkg, ver = line.split('==', 1)
            mapping[_norm_pkg(pkg)] = ver.strip()
        return mapping

    before_freeze = _freeze_map()
    for spec in added_deps:
        match = _re.match(r'^\\s*([A-Za-z0-9][A-Za-z0-9._-]*)', spec)
        if not match:
            print(
                f'[phase_a] conflict: invalid added dependency spec {spec!r}',
                file=sys.stderr,
                flush=True,
            )
            raise SystemExit(1)
        norm_name = _norm_pkg(match.group(1))
        if norm_name in before_freeze:
            print(
                f'[phase_a] conflict: added dependency {spec!r} conflicts with already-installed '
                f'package {norm_name}=={before_freeze[norm_name]}',
                file=sys.stderr,
                flush=True,
            )
            raise SystemExit(1)

    constraints_path = pathlib.Path('/tmp/.mesh_declared_constraints.txt')
    constraints_lines = [f'{pkg}=={ver}' for pkg, ver in sorted(before_freeze.items())]
    constraints_text = '\\n'.join(constraints_lines) + ('\\n' if constraints_lines else '')
    constraints_path.write_text(constraints_text, encoding='utf-8')
    try:
        uv_add = [
            'uv', 'pip', 'install', '--python', VENV_PY, '-c', str(constraints_path), *added_deps
        ]
        pip_add = [
            VENV_PY, '-m', 'pip', 'install', '--no-cache-dir',
            '-c', str(constraints_path), *added_deps
        ]
        _install_with_fallback(uv_add, pip_add)
    finally:
        constraints_path.unlink(missing_ok=True)

    after_freeze = _freeze_map()
    for pkg, old_ver in sorted(before_freeze.items()):
        new_ver = after_freeze.get(pkg)
        if new_ver != old_ver:
            print(
                f'[phase_a] conflict: declared package {pkg!r} version changed '
                f'from {old_ver!r} to {new_ver!r} while installing added dependencies',
                file=sys.stderr,
                flush=True,
            )
            raise SystemExit(1)
"""
        if install_plan.added_dependencies
        else ""
    )
    return f"""import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import urllib.request

PAYLOAD = json.loads({payload!r})
VENV_PY = '/opt/venv/bin/python'

def _run_cmd(cmd):
    print('[phase_a] running:', ' '.join(cmd), flush=True)
    return subprocess.run(cmd, check=False)

def _install_with_fallback(uv_cmd, pip_cmd):
    try:
        proc = _run_cmd(uv_cmd)
        if proc.returncode == 0:
            return
        print(f'[phase_a] uv exited {{proc.returncode}}; falling back to pip', \
file=sys.stderr, flush=True)
    except FileNotFoundError:
        print('[phase_a] uv not found; falling back to pip', file=sys.stderr, flush=True)
    proc = _run_cmd(pip_cmd)
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)

strategy = PAYLOAD['strategy']
if strategy == 'requirements':
    _install_with_fallback(
        ['uv', 'pip', 'install', '--python', VENV_PY, '-r', '/repo/requirements.txt'],
        [VENV_PY, '-m', 'pip', 'install', '--no-cache-dir', '-r', '/repo/requirements.txt'],
    )
elif strategy in ('pyproject', 'setup_py'):
    build_dir = pathlib.Path('/tmp/build-src')
    if build_dir.exists():
        shutil.rmtree(build_dir)
    shutil.copytree('/repo', build_dir)
    try:
        _install_with_fallback(
            ['uv', 'pip', 'install', '--python', VENV_PY, str(build_dir)],
            [VENV_PY, '-m', 'pip', 'install', '--no-cache-dir', str(build_dir)],
        )
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)
elif strategy == 'conda':
    deps = PAYLOAD['dependencies']
    if deps:
        _install_with_fallback(
            ['uv', 'pip', 'install', '--python', VENV_PY, *deps],
            [VENV_PY, '-m', 'pip', 'install', '--no-cache-dir', *deps],
        )

{added_deps_block}
freeze_out = None
for freeze_cmd in (['uv', 'pip', 'freeze', '--python', VENV_PY], [VENV_PY, '-m', 'pip', 'freeze']):
    try:
        proc = subprocess.run(freeze_cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            freeze_out = proc.stdout
            break
    except FileNotFoundError:
        continue
if freeze_out is None:
    raise SystemExit(1)
pathlib.Path('/opt/venv/.mesh_pip_freeze.txt').write_text(freeze_out, encoding='utf-8')

manifest = {{}}
for item in PAYLOAD['artifacts']:
    url = item['url']
    relpath = item['relpath']
    expected_sha = item['sha256']
    dest = pathlib.Path('/cache') / relpath
    dest.parent.mkdir(parents=True, exist_ok=True)
    hasher = hashlib.sha256()
    size = 0
    print(f'[phase_a] prefetching {{url}} -> {{dest}}', flush=True)
    with urllib.request.urlopen(url, timeout=60) as resp, dest.open('wb') as fh:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
            fh.write(chunk)
            size += len(chunk)
    digest = hasher.hexdigest()
    if expected_sha and digest.lower() != expected_sha.lower():
        print(f'[phase_a] sha256 mismatch for {{relpath}}: \
got {{digest}}, expected {{expected_sha}}', file=sys.stderr, flush=True)
        raise SystemExit(1)
    manifest[relpath] = {{'url': url, 'sha256': digest, 'size_bytes': size}}

manifest_path = pathlib.Path('/cache/.manifest.json')
tmp_manifest = pathlib.Path('/cache/.manifest.json.tmp')
tmp_manifest.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding='utf-8')
os.replace(tmp_manifest, manifest_path)
"""


def build_sandbox_plan(
    repo_dir: str | Path,
    argv: Sequence[str],
    *,
    job_id: str,
    claim: str,
    attempt: int = 0,
    artifacts: Sequence[ArtifactSpec] = (),
    config: SandboxConfig | None = None,
    install_plan: InstallPlan | None = None,
) -> SandboxPlan:
    """Build and validate a complete two-phase SandboxPlan before starting containers."""
    safe_job = _validate_segment(job_id, "job_id")
    safe_claim = _validate_segment(claim, "claim")
    if attempt < 0:
        raise ConfigValidationError(f"attempt must be >= 0, got {attempt}")
    argv_tuple = tuple(argv)
    if not argv_tuple or any(not isinstance(arg, str) or not arg for arg in argv_tuple):
        raise ConfigValidationError("Claim argv must be a non-empty sequence of non-empty strings")

    cfg = config or SandboxConfig()
    if cfg.timeout_seconds <= 0 or cfg.phase_a_timeout_seconds <= 0:
        raise ConfigValidationError("Timeouts must be positive")
    if cfg.max_output_bytes <= 0:
        raise ConfigValidationError("max_output_bytes must be positive")
    if cfg.cache_max_bytes <= 0:
        raise ConfigValidationError("cache_max_bytes must be positive")
    if cfg.cache_max_entries <= 0:
        raise ConfigValidationError("cache_max_entries must be positive")

    resolved_repo = Path(repo_dir).expanduser().resolve()
    if not resolved_repo.is_dir():
        raise FileNotFoundError(f"Repository directory does not exist: {resolved_repo}")

    validated_artifacts = tuple(artifacts)
    for spec in validated_artifacts:
        validate_artifact_spec(spec, allowlist_domains=cfg.allowlist_hosts)

    plan = install_plan or detect_env(resolved_repo)
    if plan.unsupported_python or plan.python_version not in SUPPORTED_PYTHON_VERSIONS:
        raise UnsupportedEnvironmentError(
            f"Unsupported Python environment for {resolved_repo}: "
            f"version={plan.python_version!r}, warnings={plan.warnings!r}"
        )
    base_image = cfg.base_images.get(plan.python_version)
    if not base_image:
        raise UnsupportedEnvironmentError(
            f"No base image configured for Python {plan.python_version!r}"
        )

    uid_suffix = os.urandom(4).hex()
    slug = _sanitize_docker_slug(f"{safe_job}-{safe_claim}-{attempt}")
    run_id = f"{slug}-{uid_suffix}"

    egress_network = NetworkSpec(
        name=f"mesh-egress-{run_id}",
        proxy_container_name=f"mesh-proxy-{run_id}",
        driver="bridge",
        internal=True,
        proxy_image=cfg.proxy_image,
        external_network=cfg.external_network,
        allowlist_domains=cfg.allowlist_hosts,
    )
    repo_volume = f"mesh-repo-{run_id}"
    cache_volume = f"mesh-cache-{run_id}"
    output_volume = f"mesh-output-{run_id}"
    phase_b_image_tag = f"mesh-phase-b-{run_id}:latest"

    common_labels = {
        "mesh.run_id": run_id,
        "mesh.job_id": safe_job,
        "mesh.claim": safe_claim,
        "mesh.attempt": str(attempt),
    }

    phase_a_script = _build_phase_a_script(plan, validated_artifacts)
    phase_a_env = {
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "HTTP_PROXY": egress_network.proxy_url,
        "HTTPS_PROXY": egress_network.proxy_url,
        "http_proxy": egress_network.proxy_url,
        "https_proxy": egress_network.proxy_url,
        "NO_PROXY": "localhost,127.0.0.1",
        "no_proxy": "localhost,127.0.0.1",
    }
    phase_a_config = ContainerConfig(
        name=f"mesh-phase-a-{run_id}",
        image=base_image,
        command=("/opt/venv/bin/python", "-c", phase_a_script),
        working_dir="/repo",
        user=SANDBOX_USER,
        network_mode=egress_network.name,
        read_only=False,
        tmpfs={"/tmp": f"rw,nosuid,nodev,size={cfg.tmpfs_size}"},
        cap_drop=("ALL",),
        security_opt=("no-new-privileges:true",),
        mounts=(
            MountSpec(target="/repo", source=repo_volume, mount_type="volume", read_only=True),
            MountSpec(target="/cache", source=cache_volume, mount_type="volume", read_only=False),
        ),
        environment=phase_a_env,
        resources=cfg.resources,
        labels={**common_labels, "mesh.phase": "phase_a"},
    )

    phase_b_env = dict(cfg.extra_env)
    phase_b_env.update(
        {
            "SEED": str(cfg.seed),
            "MESH_SEED": str(cfg.seed),
            "PYTHONHASHSEED": str(cfg.seed),
            "CUBLAS_WORKSPACE_CONFIG": cfg.cublas_workspace_config,
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    phase_b_env.setdefault("HOME", "/tmp")
    phase_b_env.setdefault("HF_HUB_OFFLINE", "1")
    phase_b_env.setdefault("TRANSFORMERS_OFFLINE", "1")

    phase_b_config = ContainerConfig(
        name=f"mesh-phase-b-{run_id}",
        image=phase_b_image_tag,
        command=argv_tuple,
        working_dir="/repo",
        user=SANDBOX_USER,
        network_mode="none",
        read_only=True,
        tmpfs={"/tmp": f"rw,nosuid,nodev,size={cfg.tmpfs_size}"},
        cap_drop=("ALL",),
        security_opt=("no-new-privileges:true",),
        mounts=(
            MountSpec(target="/repo", source=repo_volume, mount_type="volume", read_only=True),
            MountSpec(target="/cache", source=cache_volume, mount_type="volume", read_only=True),
            MountSpec(target="/output", source=output_volume, mount_type="volume", read_only=False),
        ),
        environment=phase_b_env,
        resources=cfg.resources,
        labels={**common_labels, "mesh.phase": "phase_b"},
    )

    validate_container_config(
        phase_a_config,
        phase="phase_a",
        expected_egress_network=egress_network,
    )
    validate_container_config(phase_b_config, phase="phase_b")

    run_dir = Path(cfg.runs_root) / safe_job / "runs" / safe_claim / str(attempt)
    return SandboxPlan(
        run_id=run_id,
        job_id=safe_job,
        claim=safe_claim,
        attempt=attempt,
        install_plan=plan,
        egress_network=egress_network,
        repo_volume=repo_volume,
        cache_volume=cache_volume,
        output_volume=output_volume,
        phase_a_config=phase_a_config,
        phase_b_image_tag=phase_b_image_tag,
        phase_b_config=phase_b_config,
        timeout_seconds=cfg.timeout_seconds,
        phase_a_timeout_seconds=cfg.phase_a_timeout_seconds,
        max_output_bytes=cfg.max_output_bytes,
        artifacts=validated_artifacts,
        run_dir=run_dir,
    )


@dataclass(frozen=True)
class _ContainerRunOutcome:
    exit_code: int
    timed_out: bool
    output_limit_exceeded: bool
    output_limit_stream: str | None
    wall_time_seconds: float
    peak_memory_bytes: int | None
    stdout_bytes: int
    stderr_bytes: int
    stdout_truncated: bool
    stderr_truncated: bool


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _write_status(status_path: Path, payload: dict[str, Any]) -> None:
    status_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = status_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps({**payload, "updated_at": _utc_now_iso()}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp_path, status_path)


def _build_repo_tar(repo_dir: Path) -> bytes:
    buf = io.BytesIO()
    root = repo_dir.resolve()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            filenames.sort()
            rel_dir = Path(dirpath).relative_to(root)
            for name in filenames:
                file_path = Path(dirpath) / name
                if file_path.is_symlink():
                    target = file_path.resolve()
                    try:
                        target.relative_to(root)
                    except ValueError:
                        continue
                if not file_path.is_file():
                    continue
                arcname = (rel_dir / name).as_posix() if rel_dir != Path(".") else name
                info = tf.gettarinfo(str(file_path), arcname=arcname)
                info.uid = SANDBOX_UID
                info.gid = SANDBOX_GID
                info.uname = "sandbox"
                info.gname = "sandbox"
                with file_path.open("rb") as fh:
                    tf.addfile(info, fh)
    return buf.getvalue()


_ARCHIVE_SPOOL_BYTES = 4 * 1024 * 1024
_MAX_TAR_STREAM_BYTES = 2 * 1024 * 1024 * 1024


@contextlib.contextmanager
def _stream_archive_to_spool(
    container: Any,
    container_path: str,
) -> Iterator[IO[bytes] | None]:
    try:
        chunks, _ = container.get_archive(container_path)
    except NotFound:
        yield None
        return
    with tempfile.SpooledTemporaryFile(max_size=_ARCHIVE_SPOOL_BYTES, mode="w+b") as spool:
        total = 0
        for chunk in chunks:
            if not chunk:
                continue
            total += len(chunk)
            if total > _MAX_TAR_STREAM_BYTES:
                raise CacheCorruptionError(
                    f"Container archive {container_path!r} exceeds size limit "
                    f"{_MAX_TAR_STREAM_BYTES}"
                )
            spool.write(chunk)
        if total == 0:
            yield None
            return
        spool.seek(0)
        yield spool


def _extract_archive_bytes(container: Any, container_path: str) -> bytes | None:
    try:
        chunks, _ = container.get_archive(container_path)
    except NotFound:
        return None
    raw = b"".join(chunks)
    if not raw:
        return None
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tf:
        for member in tf.getmembers():
            if member.isfile():
                extracted = tf.extractfile(member)
                if extracted is not None:
                    return extracted.read()
    return None


def _extract_peak_memory(stats: dict[str, Any] | None) -> int | None:
    if not isinstance(stats, dict):
        return None
    mem_stats = stats.get("memory_stats")
    if not isinstance(mem_stats, dict):
        return None
    candidates: list[int] = []
    for key in ("max_usage", "usage"):
        val = mem_stats.get(key)
        if isinstance(val, int) and val >= 0:
            candidates.append(val)
    nested = mem_stats.get("stats")
    if isinstance(nested, dict):
        for key in ("max_usage", "peak_anon", "anon"):
            val = nested.get(key)
            if isinstance(val, int) and val >= 0:
                candidates.append(val)
    return max(candidates) if candidates else None


def _extract_cpu_pct(stats: dict[str, Any] | None) -> float:
    if not isinstance(stats, dict):
        return 0.0
    cpu_stats = stats.get("cpu_stats")
    precpu_stats = stats.get("precpu_stats")
    if not isinstance(cpu_stats, dict) or not isinstance(precpu_stats, dict):
        return 0.0
    cpu_usage = cpu_stats.get("cpu_usage")
    precpu_usage = precpu_stats.get("cpu_usage")
    if not isinstance(cpu_usage, dict) or not isinstance(precpu_usage, dict):
        return 0.0
    total = cpu_usage.get("total_usage")
    pre_total = precpu_usage.get("total_usage")
    sys_cpu = cpu_stats.get("system_cpu_usage")
    pre_sys_cpu = precpu_stats.get("system_cpu_usage")
    if not (
        isinstance(total, int)
        and isinstance(pre_total, int)
        and isinstance(sys_cpu, int)
        and isinstance(pre_sys_cpu, int)
    ):
        return 0.0
    cpu_delta = total - pre_total
    sys_delta = sys_cpu - pre_sys_cpu
    if cpu_delta <= 0 or sys_delta <= 0:
        return 0.0
    online_cpus = cpu_stats.get("online_cpus")
    if not isinstance(online_cpus, int) or online_cpus <= 0:
        percpu = cpu_usage.get("percpu_usage")
        online_cpus = len(percpu) if isinstance(percpu, list) and percpu else 1
    return round((cpu_delta / sys_delta) * online_cpus * 100.0, 2)


_UNRELATED_CONNECTION_MARKERS: tuple[str, ...] = (
    "connection aborted",
    "connection refused",
    "no such file or directory",
    "permission denied",
    "broken pipe",
    "connection reset",
    "remote end closed",
    "cannot connect to the docker daemon",
    "name or service not known",
)


def _iter_exception_chain(exc: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        chain.append(cur)
        if cur.__cause__ is not None:
            stack.append(cur.__cause__)
        if cur.__context__ is not None:
            stack.append(cur.__context__)
        for arg in getattr(cur, "args", ()):
            if isinstance(arg, BaseException):
                stack.append(arg)
    return chain


def _is_wait_timeout_exception(
    exc: BaseException,
    *,
    elapsed: float,
    timeout_seconds: float,
) -> bool:
    if isinstance(exc, APIError):
        return False

    chain = _iter_exception_chain(exc)
    for err in chain:
        if isinstance(err, (TimeoutError, requests.exceptions.Timeout)):
            return True

    if any(
        isinstance(
            err,
            (
                ConnectionAbortedError,
                ConnectionRefusedError,
                FileNotFoundError,
                PermissionError,
                BrokenPipeError,
                ConnectionResetError,
            ),
        )
        for err in chain
    ):
        return False

    messages = [str(err).lower() for err in chain]
    if any(any(marker in msg for marker in _UNRELATED_CONNECTION_MARKERS) for msg in messages):
        return False

    if any("timed out" in msg or "timeout" in msg for msg in messages):
        return True

    return isinstance(exc, requests.exceptions.ConnectionError) and elapsed >= timeout_seconds


def _safe_kill(container: Any) -> None:
    with contextlib.suppress(NotFound, APIError, DockerException):
        container.kill()


def _close_stream(stream_obj: Any) -> None:
    close_fn = getattr(stream_obj, "close", None)
    if callable(close_fn):
        with contextlib.suppress(Exception):
            close_fn()


def _stream_and_wait_container(
    container: Any,
    *,
    stdout_path: Path,
    stderr_path: Path,
    timeout_seconds: float,
    max_output_bytes: int,
    event_callback: Callable[[str, dict[str, Any]], None] | None = None,
    sample_interval_seconds: float = 2.0,
    stream_drain_timeout_seconds: float | None = None,
) -> _ContainerRunOutcome:
    drain_timeout = (
        DEFAULT_STREAM_DRAIN_TIMEOUT_SECONDS
        if stream_drain_timeout_seconds is None
        else stream_drain_timeout_seconds
    )
    if drain_timeout <= 0:
        raise ConfigValidationError("stream_drain_timeout_seconds must be positive")

    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_path.parent.mkdir(parents=True, exist_ok=True)

    # Establish the HTTP-upgraded attach stream before starting the container so
    # fast/immediate-exit containers cannot finish before stdout/stderr attach.
    log_iter: Any = container.attach(
        stdout=True,
        stderr=True,
        stream=True,
        logs=True,
        demux=True,
    )
    if log_iter is None or not isinstance(log_iter, Iterable):
        _close_stream(log_iter)
        raise SandboxError("Container attach did not return a readable stream")

    stdout_bytes = 0
    stderr_bytes = 0
    stdout_truncated = False
    stderr_truncated = False
    output_limit_exceeded = False
    output_limit_stream: str | None = None
    peak_memory_bytes: int | None = None
    stream_error: BaseException | None = None
    stop_stats = threading.Event()
    kill_lock = threading.Lock()

    def _trigger_output_kill(stream_name: str) -> None:
        nonlocal output_limit_exceeded, output_limit_stream
        with kill_lock:
            if not output_limit_exceeded:
                output_limit_exceeded = True
                output_limit_stream = stream_name
                _safe_kill(container)

    def _write_chunk(
        fh: Any,
        chunk: bytes,
        current_bytes: int,
        stream_name: str,
    ) -> tuple[int, bool]:
        if current_bytes + len(chunk) > max_output_bytes:
            remaining = max(0, max_output_bytes - current_bytes)
            if remaining:
                fh.write(chunk[:remaining])
                current_bytes += remaining
            fh.flush()
            _trigger_output_kill(stream_name)
            return current_bytes, True
        fh.write(chunk)
        fh.flush()
        return current_bytes + len(chunk), False

    def _stream_logs() -> None:
        nonlocal stdout_bytes, stderr_bytes, stdout_truncated, stderr_truncated, stream_error
        try:
            with stdout_path.open("wb") as out_fh, stderr_path.open("wb") as err_fh:
                for item in log_iter:
                    if isinstance(item, tuple):
                        if len(item) != 2:
                            raise ValueError(
                                f"Expected 2-tuple from demuxed stream, got len={len(item)}"
                            )
                        out_chunk, err_chunk = item
                    else:
                        out_chunk, err_chunk = item, None

                    if out_chunk:
                        stdout_bytes, hit_limit = _write_chunk(
                            out_fh, out_chunk, stdout_bytes, "stdout"
                        )
                        if hit_limit:
                            stdout_truncated = True
                            break

                    if err_chunk:
                        stderr_bytes, hit_limit = _write_chunk(
                            err_fh, err_chunk, stderr_bytes, "stderr"
                        )
                        if hit_limit:
                            stderr_truncated = True
                            break
        except Exception as exc:
            stream_error = exc
        finally:
            _close_stream(log_iter)

    def _poll_stats() -> None:
        nonlocal peak_memory_bytes
        last_sample_at = time.monotonic()
        while not stop_stats.is_set():
            try:
                snapshot = container.stats(stream=False)
                observed = _extract_peak_memory(snapshot)
                if observed is not None:
                    peak_memory_bytes = (
                        observed if peak_memory_bytes is None else max(peak_memory_bytes, observed)
                    )
                now = time.monotonic()
                if event_callback is not None and (now - last_sample_at) >= sample_interval_seconds:
                    last_sample_at = now
                    mem_mb = round((observed or 0) / (1024 * 1024), 3)
                    cpu_pct = _extract_cpu_pct(snapshot)
                    with contextlib.suppress(Exception):
                        event_callback(
                            "resource_sample",
                            {
                                "cpu_pct": cpu_pct,
                                "mem_mb": mem_mb,
                                "elapsed_s": round(now - start, 3),
                                "timeout_s": timeout_seconds,
                            },
                        )
            except (NotFound, APIError, DockerException, OSError):
                break
            stop_stats.wait(min(0.25, sample_interval_seconds))

    start = time.monotonic()
    try:
        container.start()
    except Exception:
        _close_stream(log_iter)
        raise

    log_thread = threading.Thread(target=_stream_logs, daemon=True)
    stats_thread = threading.Thread(target=_poll_stats, daemon=True)
    log_thread.start()
    stats_thread.start()

    timed_out = False
    exit_code = -1
    try:
        wait_res = container.wait(timeout=timeout_seconds)
        if isinstance(wait_res, dict):
            exit_code = int(wait_res.get("StatusCode", -1))
        else:
            exit_code = int(wait_res)
    except Exception as exc:
        elapsed = time.monotonic() - start
        is_timeout = _is_wait_timeout_exception(
            exc,
            elapsed=elapsed,
            timeout_seconds=timeout_seconds,
        )
        if is_timeout and not output_limit_exceeded:
            timed_out = True
            exit_code = 124
            _safe_kill(container)
        elif output_limit_exceeded:
            exit_code = 137
        else:
            stop_stats.set()
            _close_stream(log_iter)
            log_thread.join(timeout=min(drain_timeout, 2.0))
            stats_thread.join(timeout=1.0)
            raise
    finally:
        stop_stats.set()

    wall_time = time.monotonic() - start
    if timed_out or output_limit_exceeded:
        log_thread.join(timeout=min(drain_timeout, 2.0))
        if log_thread.is_alive():
            _close_stream(log_iter)
            log_thread.join(timeout=2.0)
    else:
        log_thread.join(timeout=drain_timeout)
        if log_thread.is_alive():
            _close_stream(log_iter)
            log_thread.join(timeout=2.0)
            stats_thread.join(timeout=1.0)
            if stream_error is not None:
                raise stream_error
            raise SandboxError(f"Timed out draining container output stream after {drain_timeout}s")

    stats_thread.join(timeout=1.0)

    with contextlib.suppress(NotFound, APIError, DockerException, OSError):
        final_mem = _extract_peak_memory(container.stats(stream=False))
        if final_mem is not None:
            peak_memory_bytes = (
                final_mem if peak_memory_bytes is None else max(peak_memory_bytes, final_mem)
            )

    if stream_error is not None and not output_limit_exceeded and not timed_out:
        raise stream_error

    if output_limit_exceeded and exit_code == 0:
        exit_code = 137

    return _ContainerRunOutcome(
        exit_code=exit_code,
        timed_out=timed_out,
        output_limit_exceeded=output_limit_exceeded,
        output_limit_stream=output_limit_stream,
        wall_time_seconds=wall_time,
        peak_memory_bytes=peak_memory_bytes,
        stdout_bytes=stdout_bytes,
        stderr_bytes=stderr_bytes,
        stdout_truncated=stdout_truncated,
        stderr_truncated=stderr_truncated,
    )


def _init_repo_volume(
    client: Any,
    *,
    repo_volume: str,
    base_image: str,
    repo_dir: Path,
    run_id: str,
    labels: dict[str, str],
    created_containers: list[Any],
) -> None:
    tar_bytes = _build_repo_tar(repo_dir)
    init_config = ContainerConfig(
        name=f"mesh-init-{run_id}",
        image=base_image,
        command=("/bin/true",),
        working_dir="/repo",
        user=SANDBOX_USER,
        network_mode="none",
        read_only=True,
        tmpfs={},
        cap_drop=("ALL",),
        security_opt=("no-new-privileges:true",),
        mounts=(
            MountSpec(target="/repo", source=repo_volume, mount_type="volume", read_only=False),
        ),
        environment={},
        resources=ResourceLimits(),
        labels={**labels, "mesh.phase": "init"},
    )
    _validate_mounts_common(init_config.mounts)
    init_container = client.containers.create(**init_config.to_docker_kwargs())
    created_containers.append(init_container)
    init_container.put_archive("/repo", tar_bytes)
    with contextlib.suppress(NotFound, APIError, DockerException):
        init_container.remove(force=True)
        created_containers.remove(init_container)


def _start_egress_proxy(
    client: Any,
    *,
    network_spec: NetworkSpec,
    labels: dict[str, str],
    created_networks: list[Any],
    created_containers: list[Any],
) -> tuple[Any, Any]:
    if not network_spec.internal:
        raise ConfigValidationError("Phase A egress network must be internal=True")
    egress_net = client.networks.create(
        name=network_spec.name,
        driver=network_spec.driver,
        internal=True,
        labels=labels,
    )
    created_networks.append(egress_net)

    proxy_container = client.containers.create(
        name=network_spec.proxy_container_name,
        image=network_spec.proxy_image,
        network_mode=network_spec.external_network,
        read_only=True,
        tmpfs={
            "/tmp": "rw,nosuid,nodev,size=64m",
            "/var/spool/squid": "rw,nosuid,nodev,size=32m",
        },
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        labels={**labels, "mesh.phase": "egress_proxy"},
        auto_remove=False,
    )
    created_containers.append(proxy_container)
    egress_net.connect(proxy_container, aliases=[network_spec.proxy_container_name])
    proxy_container.start()
    return egress_net, proxy_container


def _remove_container_now(container: Any, created_containers: list[Any]) -> None:
    with contextlib.suppress(NotFound, APIError, DockerException):
        container.remove(force=True)
    if container in created_containers:
        created_containers.remove(container)


def _remove_network_now(network: Any, created_networks: list[Any]) -> None:
    with contextlib.suppress(NotFound, APIError, DockerException):
        network.remove()
    if network in created_networks:
        created_networks.remove(network)


def _cleanup_docker_resources(
    client: Any,
    *,
    created_containers: list[Any],
    committed_image_tag: str | None,
    created_networks: list[Any],
    created_volumes: list[Any],
) -> None:
    for container in reversed(list(created_containers)):
        with contextlib.suppress(NotFound, APIError, DockerException):
            container.remove(force=True)
    created_containers.clear()

    if committed_image_tag is not None:
        with contextlib.suppress(ImageNotFound, NotFound, APIError, DockerException):
            client.images.remove(image=committed_image_tag, force=True)

    for network in reversed(list(created_networks)):
        with contextlib.suppress(NotFound, APIError, DockerException):
            network.remove()
    created_networks.clear()

    for volume in reversed(list(created_volumes)):
        with contextlib.suppress(NotFound, APIError, DockerException):
            volume.remove(force=True)
    created_volumes.clear()


def _recreate_cache_volume(
    client: Any,
    *,
    cache_volume: str,
    labels: dict[str, str],
    created_volumes: list[Any],
) -> None:
    for vol in list(created_volumes):
        if getattr(vol, "name", None) == cache_volume:
            with contextlib.suppress(NotFound, APIError, DockerException):
                vol.remove(force=True)
            created_volumes.remove(vol)
    created_volumes.append(client.volumes.create(name=cache_volume, labels=labels))


def _resolve_base_image_info(client: Any, image_name: str) -> tuple[str, str]:
    image_digest = image_name
    platform_tag = default_platform_tag()
    with contextlib.suppress(Exception):
        img_obj = client.images.get(image_name)
        attrs = getattr(img_obj, "attrs", None) or {}
        repo_digests = attrs.get("RepoDigests") or []
        if isinstance(repo_digests, list) and repo_digests:
            first_digest = str(repo_digests[0])
            image_digest = first_digest.split("@", 1)[1] if "@" in first_digest else first_digest
        elif getattr(img_obj, "id", None):
            image_digest = str(img_obj.id)
        img_os = attrs.get("Os")
        img_arch = attrs.get("Architecture")
        if isinstance(img_os, str) or isinstance(img_arch, str):
            platform_tag = default_platform_tag(
                image_os=img_os if isinstance(img_os, str) else None,
                image_arch=img_arch if isinstance(img_arch, str) else None,
            )
    return image_digest, platform_tag


def _restore_cached_phase_b_image(
    client: Any,
    *,
    plan: SandboxPlan,
    cache_entry: Any,
    labels: dict[str, str],
    created_containers: list[Any],
) -> str:
    restore_config = ContainerConfig(
        name=f"mesh-cache-restore-{plan.run_id}",
        image=plan.phase_a_config.image,
        command=("/bin/true",),
        working_dir="/repo",
        user=SANDBOX_USER,
        network_mode="none",
        read_only=False,
        tmpfs={},
        cap_drop=("ALL",),
        security_opt=("no-new-privileges:true",),
        mounts=(
            MountSpec(
                target="/cache",
                source=plan.cache_volume,
                mount_type="volume",
                read_only=False,
            ),
        ),
        environment={},
        resources=ResourceLimits(),
        labels={**labels, "mesh.phase": "cache_restore"},
    )
    _validate_mounts_common(restore_config.mounts)
    restore_container = client.containers.create(**restore_config.to_docker_kwargs())
    created_containers.append(restore_container)
    try:
        with cache_entry.open_venv_tar() as venv_stream:
            restore_container.put_archive("/opt/venv", venv_stream)
        with cache_entry.open_cache_tar() as cache_stream:
            if cache_stream is not None:
                restore_container.put_archive("/cache", cache_stream)
        repo_tag, tag_part = plan.phase_b_image_tag.rsplit(":", 1)
        restore_container.commit(repository=repo_tag, tag=tag_part)
        return plan.phase_b_image_tag
    finally:
        _remove_container_now(restore_container, created_containers)


def run_in_sandbox(
    repo_dir: str | Path,
    argv: Sequence[str],
    *,
    job_id: str,
    claim: str,
    attempt: int = 0,
    artifacts: Sequence[ArtifactSpec] = (),
    config: SandboxConfig | None = None,
    install_plan: InstallPlan | None = None,
    docker_client: Any | None = None,
    event_callback: Callable[[str, dict[str, Any]], None] | None = None,
    sample_interval_seconds: float = 2.0,
    repo_revision: str | None = None,
    repo_source: str | None = None,
) -> SandboxResult:
    """Execute a claim inside the hardened two-phase Docker sandbox."""
    cfg = config or SandboxConfig()
    resolved_repo = Path(repo_dir).expanduser().resolve()
    plan = build_sandbox_plan(
        resolved_repo,
        argv,
        job_id=job_id,
        claim=claim,
        attempt=attempt,
        artifacts=artifacts,
        config=cfg,
        install_plan=install_plan,
    )

    run_dir = plan.run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = run_dir / "stdout.txt"
    stderr_path = run_dir / "stderr.txt"
    phase_a_stdout_path = run_dir / "phase_a_stdout.txt"
    phase_a_stderr_path = run_dir / "phase_a_stderr.txt"
    status_path = run_dir / "status.json"
    pip_freeze_path = run_dir / "pip_freeze.txt"
    artifact_hashes_path = run_dir / "artifact_hashes.json"

    for empty_file in (stdout_path, stderr_path, phase_a_stdout_path, phase_a_stderr_path):
        empty_file.write_bytes(b"")

    owns_client = docker_client is None
    client: Any = docker.from_env() if docker_client is None else docker_client

    created_containers: list[Any] = []
    created_networks: list[Any] = []
    created_volumes: list[Any] = []
    committed_image_tag: str | None = None

    final_outcome = "failed"
    final_reason: str | None = "error"
    final_exit_code: int | None = None
    final_timed_out = False
    final_output_limit_exceeded = False
    final_wall_time: float | None = None
    final_peak_memory: int | None = None

    def _status_payload(phase: str, outcome: str, **extra: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "job_id": plan.job_id,
            "claim": plan.claim,
            "attempt": plan.attempt,
            "run_id": plan.run_id,
            "phase": phase,
            "outcome": outcome,
        }
        data.update(extra)
        return data

    _write_status(status_path, _status_payload("initializing", "running"))

    try:
        vol_labels = {
            "mesh.run_id": plan.run_id,
            "mesh.job_id": plan.job_id,
            "mesh.claim": plan.claim,
        }
        for vol_name in (plan.repo_volume, plan.cache_volume, plan.output_volume):
            created_volumes.append(client.volumes.create(name=vol_name, labels=vol_labels))

        _init_repo_volume(
            client,
            repo_volume=plan.repo_volume,
            base_image=plan.phase_a_config.image,
            repo_dir=resolved_repo,
            run_id=plan.run_id,
            labels=vol_labels,
            created_containers=created_containers,
        )

        def _emit_event(event_type: str, payload: dict[str, Any]) -> None:
            if event_callback is None:
                return
            with contextlib.suppress(Exception):
                event_callback(event_type, payload)

        _emit_event("claim_started", {"argv": list(argv)})

        image_digest, platform_tag = _resolve_base_image_info(client, plan.phase_a_config.image)
        cache_eligible = (
            cfg.cache_enabled
            and cfg.cache_dir is not None
            and (
                plan.install_plan.strategy != "none"
                or bool(plan.artifacts)
                or bool(plan.install_plan.added_dependencies)
            )
        )
        cache_mgr: DependencyCache | None = None
        cache_key: str | None = None
        cache_inputs: Any = None
        cache_entry: Any = None
        if cache_eligible and cfg.cache_dir is not None:
            with contextlib.suppress(CacheError, OSError):
                cache_mgr = DependencyCache(
                    cfg.cache_dir,
                    max_bytes=cfg.cache_max_bytes,
                    max_entries=cfg.cache_max_entries,
                )
                validated_artifact_tuples = tuple(
                    (
                        *validate_artifact_spec(spec, allowlist_domains=cfg.allowlist_hosts),
                        spec.sha256,
                    )
                    for spec in plan.artifacts
                )
                cache_key, cache_inputs = compute_cache_key(
                    repo_dir=resolved_repo,
                    install_plan=plan.install_plan,
                    base_image=plan.phase_a_config.image,
                    base_image_digest=image_digest,
                    artifacts=validated_artifact_tuples,
                    allowlist_hosts=cfg.allowlist_hosts,
                    repo_revision=repo_revision,
                    repo_source=repo_source,
                    platform_tag=platform_tag,
                )
                cache_entry = cache_mgr.lookup(cache_key, expected_inputs=cache_inputs)

        cache_hit = False
        phase_a_wall_time = 0.0
        pip_freeze: tuple[str, ...] = ()
        artifact_hashes: dict[str, str] = {}

        if cache_entry is not None and cache_key is not None:
            _write_status(
                status_path,
                _status_payload("phase_a", "cache_hit", cache_key=cache_key),
            )
            try:
                committed_image_tag = _restore_cached_phase_b_image(
                    client,
                    plan=plan,
                    cache_entry=cache_entry,
                    labels=vol_labels,
                    created_containers=created_containers,
                )
                pip_freeze = cache_entry.pip_freeze
                artifact_hashes = dict(cache_entry.artifact_hashes)
                pip_freeze_path.write_text(
                    "\n".join(pip_freeze) + ("\n" if pip_freeze else ""),
                    encoding="utf-8",
                )
                artifact_hashes_path.write_text(
                    json.dumps(cache_entry.artifact_manifest, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
                phase_a_stdout_path.write_text(
                    f"[phase_a] cache hit {cache_key}; skipped proxy install/prefetch\n",
                    encoding="utf-8",
                )
                _emit_event("phase_started", {"phase": "A_install", "network": "none"})
                _emit_event(
                    "log_line",
                    {
                        "stream": "stdout",
                        "line": f"[phase_a] cache hit {cache_key}; skipped proxy install/prefetch",
                    },
                )
                cache_hit = True
            except (CacheCorruptionError, CacheError):
                if committed_image_tag is not None:
                    with contextlib.suppress(ImageNotFound, NotFound, APIError, DockerException):
                        client.images.remove(image=committed_image_tag, force=True)
                    committed_image_tag = None
                _recreate_cache_volume(
                    client,
                    cache_volume=plan.cache_volume,
                    labels=vol_labels,
                    created_volumes=created_volumes,
                )
                if cache_mgr is not None:
                    with contextlib.suppress(CacheError, OSError):
                        cache_mgr.invalidate(cache_key)
                cache_entry = None
            except (APIError, DockerException, OSError):
                if committed_image_tag is not None:
                    with contextlib.suppress(ImageNotFound, NotFound, APIError, DockerException):
                        client.images.remove(image=committed_image_tag, force=True)
                    committed_image_tag = None
                _recreate_cache_volume(
                    client,
                    cache_volume=plan.cache_volume,
                    labels=vol_labels,
                    created_volumes=created_volumes,
                )
                cache_entry = None

        if not cache_hit:
            # Phase A: dependency install + artifact prefetch via allowlist proxy
            _write_status(status_path, _status_payload("phase_a", "running"))
            _emit_event("phase_started", {"phase": "A_install", "network": "allowlist"})
            egress_net, proxy_container = _start_egress_proxy(
                client,
                network_spec=plan.egress_network,
                labels=vol_labels,
                created_networks=created_networks,
                created_containers=created_containers,
            )

            phase_a_container = client.containers.create(**plan.phase_a_config.to_docker_kwargs())
            created_containers.append(phase_a_container)

            phase_a_outcome = _stream_and_wait_container(
                phase_a_container,
                stdout_path=phase_a_stdout_path,
                stderr_path=phase_a_stderr_path,
                timeout_seconds=plan.phase_a_timeout_seconds,
                max_output_bytes=plan.max_output_bytes,
            )
            phase_a_wall_time = phase_a_outcome.wall_time_seconds

            if phase_a_outcome.timed_out:
                final_outcome = "timed_out"
                final_reason = "phase_a_timeout"
                final_exit_code = phase_a_outcome.exit_code
                final_timed_out = True
                raise PhaseAFailedError(
                    f"Phase A timed out after {plan.phase_a_timeout_seconds}s",
                    exit_code=phase_a_outcome.exit_code,
                    timed_out=True,
                    wall_time_seconds=phase_a_outcome.wall_time_seconds,
                    peak_memory_bytes=phase_a_outcome.peak_memory_bytes,
                    stdout_path=phase_a_stdout_path,
                    stderr_path=phase_a_stderr_path,
                    install_plan=plan.install_plan,
                )
            if phase_a_outcome.output_limit_exceeded:
                final_outcome = "failed"
                final_reason = "phase_a_output_limit_exceeded"
                final_exit_code = phase_a_outcome.exit_code
                final_output_limit_exceeded = True
                raise PhaseAFailedError(
                    "Phase A exceeded output size limit",
                    exit_code=phase_a_outcome.exit_code,
                    output_limit_exceeded=True,
                    wall_time_seconds=phase_a_outcome.wall_time_seconds,
                    peak_memory_bytes=phase_a_outcome.peak_memory_bytes,
                    stdout_path=phase_a_stdout_path,
                    stderr_path=phase_a_stderr_path,
                    install_plan=plan.install_plan,
                )
            if phase_a_outcome.exit_code != 0:
                final_outcome = "failed"
                final_reason = "phase_a_error"
                final_exit_code = phase_a_outcome.exit_code
                raise PhaseAFailedError(
                    f"Phase A exited with code {phase_a_outcome.exit_code}",
                    exit_code=phase_a_outcome.exit_code,
                    wall_time_seconds=phase_a_outcome.wall_time_seconds,
                    peak_memory_bytes=phase_a_outcome.peak_memory_bytes,
                    stdout_path=phase_a_stdout_path,
                    stderr_path=phase_a_stderr_path,
                    install_plan=plan.install_plan,
                )

            freeze_raw = _extract_archive_bytes(phase_a_container, "/opt/venv/.mesh_pip_freeze.txt")
            freeze_text = (
                freeze_raw.decode("utf-8", errors="replace") if freeze_raw is not None else ""
            )
            pip_freeze_path.write_text(freeze_text, encoding="utf-8")
            pip_freeze = tuple(line for line in freeze_text.splitlines() if line.strip())

            manifest_raw = _extract_archive_bytes(phase_a_container, "/cache/.manifest.json")
            manifest_obj: dict[str, Any] = {}
            if manifest_raw:
                manifest_obj = json.loads(manifest_raw.decode("utf-8"))
            artifact_hashes = {
                rel: str(entry["sha256"])
                for rel, entry in manifest_obj.items()
                if isinstance(entry, dict) and "sha256" in entry
            }
            artifact_hashes_path.write_text(
                json.dumps(manifest_obj, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

            if cache_mgr is not None and cache_key is not None and cache_inputs is not None:
                with (
                    contextlib.suppress(CacheError, OSError),
                    _stream_archive_to_spool(phase_a_container, "/opt/venv") as raw_venv_stream,
                    _stream_archive_to_spool(phase_a_container, "/cache") as raw_cache_stream,
                ):
                    if raw_venv_stream is not None:
                        cache_mgr.store(
                            cache_key,
                            cache_inputs,
                            raw_venv_tar=raw_venv_stream,
                            raw_cache_tar=raw_cache_stream,
                            pip_freeze=pip_freeze,
                            artifact_manifest=manifest_obj,
                        )

            repo_tag, tag_part = plan.phase_b_image_tag.rsplit(":", 1)
            phase_a_container.commit(repository=repo_tag, tag=tag_part)
            committed_image_tag = plan.phase_b_image_tag

            _remove_container_now(phase_a_container, created_containers)
            _remove_container_now(proxy_container, created_containers)
            _remove_network_now(egress_net, created_networks)

        # Phase B: offline, hardened claim execution
        _write_status(status_path, _status_payload("phase_b", "running"))
        _emit_event("phase_started", {"phase": "B_run", "network": "none"})
        phase_b_container = client.containers.create(**plan.phase_b_config.to_docker_kwargs())
        created_containers.append(phase_b_container)

        phase_b_outcome = _stream_and_wait_container(
            phase_b_container,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            timeout_seconds=plan.timeout_seconds,
            max_output_bytes=plan.max_output_bytes,
            event_callback=event_callback,
            sample_interval_seconds=sample_interval_seconds,
        )

        if phase_b_outcome.output_limit_exceeded:
            failure_reason: str | None = "output_limit_exceeded"
            final_outcome = "failed"
        elif phase_b_outcome.timed_out:
            failure_reason = "timeout"
            final_outcome = "timed_out"
        elif phase_b_outcome.exit_code != 0:
            failure_reason = "nonzero_exit"
            final_outcome = "failed"
        else:
            failure_reason = None
            final_outcome = "completed"

        final_reason = failure_reason
        final_exit_code = phase_b_outcome.exit_code
        final_timed_out = phase_b_outcome.timed_out
        final_output_limit_exceeded = phase_b_outcome.output_limit_exceeded
        final_wall_time = phase_b_outcome.wall_time_seconds
        final_peak_memory = phase_b_outcome.peak_memory_bytes

        oom_killed = False
        with contextlib.suppress(Exception):
            phase_b_container.reload()
            attrs = getattr(phase_b_container, "attrs", None) or {}
            state = attrs.get("State") or {}
            oom_killed = bool(state.get("OOMKilled", False))

        return SandboxResult(
            job_id=plan.job_id,
            claim=plan.claim,
            attempt=plan.attempt,
            exit_code=phase_b_outcome.exit_code,
            timed_out=phase_b_outcome.timed_out,
            output_limit_exceeded=phase_b_outcome.output_limit_exceeded,
            failure_reason=failure_reason,
            wall_time_seconds=phase_b_outcome.wall_time_seconds,
            phase_a_wall_time_seconds=phase_a_wall_time,
            peak_memory_bytes=phase_b_outcome.peak_memory_bytes,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            phase_a_stdout_path=phase_a_stdout_path,
            phase_a_stderr_path=phase_a_stderr_path,
            status_path=status_path,
            pip_freeze_path=pip_freeze_path,
            artifact_hashes_path=artifact_hashes_path,
            stdout_bytes=phase_b_outcome.stdout_bytes,
            stderr_bytes=phase_b_outcome.stderr_bytes,
            stdout_truncated=phase_b_outcome.stdout_truncated,
            stderr_truncated=phase_b_outcome.stderr_truncated,
            pip_freeze=pip_freeze,
            artifact_hashes=artifact_hashes,
            install_plan=plan.install_plan,
            plan=plan,
            image_digest=image_digest,
            oom_killed=oom_killed,
            cache_hit=cache_hit,
            cache_key=cache_key,
        )
    finally:
        with contextlib.suppress(OSError):
            _write_status(status_path, _status_payload("cleaning_up", final_outcome))
        _cleanup_docker_resources(
            client,
            created_containers=created_containers,
            committed_image_tag=committed_image_tag,
            created_networks=created_networks,
            created_volumes=created_volumes,
        )
        if owns_client:
            with contextlib.suppress(Exception):
                client.close()
        with contextlib.suppress(OSError):
            _write_status(
                status_path,
                _status_payload(
                    "done",
                    final_outcome,
                    reason=final_reason,
                    exit_code=final_exit_code,
                    timed_out=final_timed_out,
                    output_limit_exceeded=final_output_limit_exceeded,
                    wall_time_seconds=final_wall_time,
                    peak_memory_bytes=final_peak_memory,
                ),
            )
