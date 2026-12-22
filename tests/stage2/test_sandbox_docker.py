# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Docker-daemon integration tests for the Stage 2 sandbox (skipped when Docker is absent)."""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path
from typing import Any

import docker
import pytest

from mesh.runner.sandbox import (
    DEFAULT_NANO_CPUS,
    DEFAULT_PIDS_LIMIT,
    ResourceLimits,
    SandboxConfig,
    run_in_sandbox,
)

FIXTURES_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "repos"
DEFAULT_DOCKER_TEST_MEM_MB = 1024
_INT_RE = re.compile(r"^[+-]?[0-9]+$")

pytestmark = pytest.mark.docker


def _resolve_docker_test_mem_mb() -> int:
    """Resolve test-only memory limit (MiB) from MESH_DOCKER_TEST_MEM_MB or default 1024."""
    raw = os.environ.get("MESH_DOCKER_TEST_MEM_MB")
    if raw is None:
        return DEFAULT_DOCKER_TEST_MEM_MB
    cleaned = raw.strip()
    if not cleaned or not _INT_RE.fullmatch(cleaned):
        raise ValueError(
            f"MESH_DOCKER_TEST_MEM_MB must be a positive integer (MiB), got {raw!r}"
        )
    value = int(cleaned)
    if value <= 0:
        raise ValueError(
            f"MESH_DOCKER_TEST_MEM_MB must be a positive integer > 0 (MiB), got {raw!r}"
        )
    return value


def _docker_test_resources() -> ResourceLimits:
    """Build VM-appropriate ResourceLimits preserving CPU, PID, and memory/swap caps."""
    mem_bytes = _resolve_docker_test_mem_mb() * 1024 * 1024
    return ResourceLimits(
        pids_limit=DEFAULT_PIDS_LIMIT,
        mem_limit=mem_bytes,
        memswap_limit=mem_bytes,
        nano_cpus=DEFAULT_NANO_CPUS,
    )


def _assert_no_leftover_resources(job_id: str) -> None:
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
        images = [
            tag
            for img in client.images.list()
            for tag in (getattr(img, "tags", None) or [])
            if tag.startswith(f"mesh-phase-b-{job_id}-")
        ]
        assert containers == [], f"Leftover containers for {job_id}: {containers}"
        assert volumes == [], f"Leftover volumes for {job_id}: {volumes}"
        assert networks == [], f"Leftover networks for {job_id}: {networks}"
        assert images == [], f"Leftover committed images for {job_id}: {images}"
    finally:
        with contextlib.suppress(Exception):
            client.close()


def _make_benign_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "benign_repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text("benign sandbox attach test repo\n", encoding="utf-8")
    return repo


def test_docker_toy_noreqs_sandbox_smoke(tmp_path: Path) -> None:
    repo_dir = FIXTURES_ROOT / "toy_noreqs"
    cfg = SandboxConfig(
        runs_root=tmp_path / "runs",
        timeout_seconds=60.0,
        resources=_docker_test_resources(),
    )
    result = run_in_sandbox(
        repo_dir,
        ["/opt/venv/bin/python", "eval.py", "--seed", "42"],
        job_id="smoke-job",
        claim="toy_noreqs",
        attempt=0,
        config=cfg,
    )
    assert result.exit_code == 0
    assert result.timed_out is False
    assert "Test acc:" in result.stdout_path.read_text(encoding="utf-8")
    _assert_no_leftover_resources("smoke-job")


def test_docker_attach_immediate_exit_captures_output(tmp_path: Path) -> None:
    repo_dir = _make_benign_repo(tmp_path)
    job_id = "attach-immediate"
    cfg = SandboxConfig(
        runs_root=tmp_path / "runs",
        timeout_seconds=60.0,
        resources=_docker_test_resources(),
    )
    result = run_in_sandbox(
        repo_dir,
        ["/opt/venv/bin/python", "-c", "print('IMMEDIATE_EXIT_OK')"],
        job_id=job_id,
        claim="c1",
        attempt=0,
        config=cfg,
    )
    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.output_limit_exceeded is False
    assert result.stdout_path.read_text(encoding="utf-8") == "IMMEDIATE_EXIT_OK\n"
    assert result.stderr_path.read_text(encoding="utf-8") == ""
    assert result.stdout_bytes == len(b"IMMEDIATE_EXIT_OK\n")
    assert result.stderr_bytes == 0
    _assert_no_leftover_resources(job_id)


def test_docker_attach_separates_stdout_and_stderr(tmp_path: Path) -> None:
    repo_dir = _make_benign_repo(tmp_path)
    job_id = "attach-demux"
    cfg = SandboxConfig(
        runs_root=tmp_path / "runs",
        timeout_seconds=60.0,
        resources=_docker_test_resources(),
    )
    script = (
        "import sys; "
        "sys.stdout.write('OUT_LINE_1\\n'); sys.stdout.flush(); "
        "sys.stderr.write('ERR_LINE_1\\n'); sys.stderr.flush(); "
        "sys.stdout.write('OUT_LINE_2\\n'); sys.stdout.flush()"
    )
    result = run_in_sandbox(
        repo_dir,
        ["/opt/venv/bin/python", "-c", script],
        job_id=job_id,
        claim="c1",
        attempt=0,
        config=cfg,
    )
    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.output_limit_exceeded is False
    assert result.stdout_path.read_text(encoding="utf-8") == "OUT_LINE_1\nOUT_LINE_2\n"
    assert result.stderr_path.read_text(encoding="utf-8") == "ERR_LINE_1\n"
    assert result.stdout_bytes == len(b"OUT_LINE_1\nOUT_LINE_2\n")
    assert result.stderr_bytes == len(b"ERR_LINE_1\n")
    _assert_no_leftover_resources(job_id)


def test_docker_attach_captures_early_and_late_output(tmp_path: Path) -> None:
    repo_dir = _make_benign_repo(tmp_path)
    job_id = "attach-early-late"
    cfg = SandboxConfig(
        runs_root=tmp_path / "runs",
        timeout_seconds=60.0,
        resources=_docker_test_resources(),
    )
    script = (
        "import time; "
        "print('EARLY_LINE', flush=True); "
        "time.sleep(0.3); "
        "print('LATE_LINE', flush=True)"
    )
    result = run_in_sandbox(
        repo_dir,
        ["/opt/venv/bin/python", "-c", script],
        job_id=job_id,
        claim="c1",
        attempt=0,
        config=cfg,
    )
    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.output_limit_exceeded is False
    assert result.stdout_path.read_text(encoding="utf-8") == "EARLY_LINE\nLATE_LINE\n"
    assert result.stderr_path.read_text(encoding="utf-8") == ""
    assert result.stdout_bytes == len(b"EARLY_LINE\nLATE_LINE\n")
    assert result.stderr_bytes == 0
    _assert_no_leftover_resources(job_id)
