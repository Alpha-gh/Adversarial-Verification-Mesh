"""Pytest configuration and Docker cleanup helpers for Stage 2 security tests."""

from __future__ import annotations

import contextlib
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import docker
import pytest
from docker.errors import DockerException

REPO_ROOT = Path(__file__).resolve().parents[2]
MUTATIONS_DIR = REPO_ROOT / "benchmark" / "mutations"
if str(MUTATIONS_DIR) not in sys.path:
    sys.path.insert(0, str(MUTATIONS_DIR))

DOCKER_CHECK_TIMEOUT_SECONDS = 2


@lru_cache(maxsize=1)
def is_docker_available() -> bool:
    """Return True only if a local Docker daemon responds within ~2 seconds."""
    client = None
    try:
        client = docker.from_env(timeout=DOCKER_CHECK_TIMEOUT_SECONDS)
        client.ping()
        return True
    except (DockerException, OSError, TimeoutError):
        return False
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()


def pytest_runtest_setup(item: pytest.Item) -> None:
    if "docker" in item.keywords and not is_docker_available():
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
