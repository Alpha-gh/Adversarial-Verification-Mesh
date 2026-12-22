# Stage 2 · Security & mutation tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Pytest configuration and Docker cleanup helpers for Stage 2 security tests."""

from __future__ import annotations

import contextlib
import os
import re
import sys
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import docker
import pytest
from docker.errors import DockerException

REPO_ROOT = Path(__file__).resolve().parents[2]
MUTATIONS_DIR = REPO_ROOT / "benchmark" / "mutations"
if str(MUTATIONS_DIR) not in sys.path:
    sys.path.insert(0, str(MUTATIONS_DIR))

DOCKER_CHECK_TIMEOUT_SECONDS = 2
_URL_USERINFO_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s@]+@")
_KV_SECRET_RE = re.compile(r"(?i)\b(token|password|passwd|secret|api_key)=([^\s&;]+)")
_EnvCacheKey = tuple[str | None, str | None, str | None, str | None, str | None]
_LAST_PROBE_ERRORS: dict[_EnvCacheKey, str | None] = {}


def _redact_diagnostic_text(text: str) -> str:
    redacted = _URL_USERINFO_RE.sub(r"\1***@", text)
    return _KV_SECRET_RE.sub(r"\1=<redacted>", redacted)


def _redact_endpoint_url(raw_url: str) -> str:
    cleaned = raw_url.strip()
    if not cleaned:
        return "<empty>"
    parsed = urlsplit(cleaned)
    if not parsed.scheme:
        return _redact_diagnostic_text(cleaned)

    netloc = parsed.netloc
    if parsed.username is not None or parsed.password is not None:
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port_part = f":{parsed.port}" if parsed.port is not None else ""
        netloc = f"***@{host}{port_part}"

    query = "<redacted>" if parsed.query else ""
    return _redact_diagnostic_text(
        urlunsplit((parsed.scheme, netloc, parsed.path, query, ""))
    )


def describe_docker_endpoint(env: Mapping[str, str] | None = None) -> str:
    """Return a redacted summary of the configured Docker endpoint without daemon access."""
    source = os.environ if env is None else env
    docker_host = source.get("DOCKER_HOST")
    docker_context = source.get("DOCKER_CONTEXT")
    xdg_runtime_dir = source.get("XDG_RUNTIME_DIR")

    parts: list[str] = []
    if docker_host:
        parts.append(f"DOCKER_HOST={_redact_endpoint_url(docker_host)}")
    elif docker_context:
        parts.append(f"DOCKER_HOST unset; DOCKER_CONTEXT={docker_context!r}")
    else:
        parts.append(
            "DOCKER_HOST unset (Docker SDK uses active CLI context or default "
            "unix:///var/run/docker.sock)"
        )

    if xdg_runtime_dir:
        sock_path = Path(xdg_runtime_dir) / "docker.sock"
        sock_state = "exists" if sock_path.exists() else "missing"
        parts.append(f"rootless_socket={sock_path} ({sock_state})")
    if not docker_host:
        parts.append(
            "hint: for rootless Docker, export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock"
        )
    return "; ".join(parts)


def is_strict_docker_required(env: Mapping[str, str] | None = None) -> bool:
    """Return True only when MESH_REQUIRE_DOCKER is set to exact '1'."""
    source = os.environ if env is None else env
    return source.get("MESH_REQUIRE_DOCKER") == "1"


def _docker_env_cache_key() -> tuple[str | None, str | None, str | None, str | None, str | None]:
    return (
        os.environ.get("DOCKER_HOST"),
        os.environ.get("DOCKER_CONTEXT"),
        os.environ.get("DOCKER_CONFIG"),
        os.environ.get("DOCKER_TLS_VERIFY"),
        os.environ.get("DOCKER_CERT_PATH"),
    )


@lru_cache(maxsize=4)
def _probe_docker_cached(
    env_key: tuple[str | None, str | None, str | None, str | None, str | None],
) -> bool:
    client = None
    try:
        client = docker.from_env(timeout=DOCKER_CHECK_TIMEOUT_SECONDS)
        client.ping()
        _LAST_PROBE_ERRORS[env_key] = None
        return True
    except (DockerException, OSError, TimeoutError) as exc:
        _LAST_PROBE_ERRORS[env_key] = _redact_diagnostic_text(f"{type(exc).__name__}: {exc}")
        return False
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()


def clear_docker_availability_cache() -> None:
    """Clear cached Docker daemon availability probes (used by tests)."""
    _probe_docker_cached.cache_clear()
    _LAST_PROBE_ERRORS.clear()


def is_docker_available() -> bool:
    """Return True only if a local Docker daemon responds within ~2 seconds."""
    return _probe_docker_cached(_docker_env_cache_key())


def pytest_runtest_setup(item: pytest.Item) -> None:
    if "docker" not in item.keywords:
        return
    if is_docker_available():
        return
    if is_strict_docker_required():
        detail = _LAST_PROBE_ERRORS.get(_docker_env_cache_key())
        reason = detail or "Docker daemon ping failed or timed out"
        endpoint = describe_docker_endpoint()
        pytest.fail(
            f"MESH_REQUIRE_DOCKER=1 is set, but Docker daemon is unavailable "
            f"({endpoint}; error={reason})",
            pytrace=False,
        )
    pytest.skip("Docker daemon is not available")


def assert_no_leftover_mesh_docker_resources(job_id: str) -> None:
    """Assert no Docker containers, volumes, or networks remain for job_id."""
    client: Any = docker.from_env(timeout=5)
    try:
        containers = [
            c.name
            for c in client.containers.list(all=True, filters={"label": f"mesh.job_id={job_id}"})
        ]
        volumes = [
            v.name
            for v in client.volumes.list(filters={"label": f"mesh.job_id={job_id}"})
        ]
        networks = [
            n.name
            for n in client.networks.list(filters={"label": f"mesh.job_id={job_id}"})
        ]
        assert containers == [], f"Leftover containers for {job_id}: {containers}"
        assert volumes == [], f"Leftover volumes for {job_id}: {volumes}"
        assert networks == [], f"Leftover networks for {job_id}: {networks}"
    finally:
        with contextlib.suppress(Exception):
            client.close()
