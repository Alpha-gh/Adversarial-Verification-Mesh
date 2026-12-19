"""Pytest fixtures and Docker daemon detection for Stage 2 tests."""

from __future__ import annotations

import contextlib
from functools import lru_cache

import pytest
from docker.errors import DockerException

import docker

DOCKER_CHECK_TIMEOUT_SECONDS = 2


@lru_cache(maxsize=1)
def is_docker_available() -> bool:
    """Return True only if a Docker daemon responds within ~2 seconds."""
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
