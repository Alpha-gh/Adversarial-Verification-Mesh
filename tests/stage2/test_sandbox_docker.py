"""Docker-daemon integration tests for the Stage 2 sandbox (skipped when Docker is absent)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mesh.runner.sandbox import SandboxConfig, run_in_sandbox

FIXTURES_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "repos"

pytestmark = pytest.mark.docker


def test_docker_toy_noreqs_sandbox_smoke(tmp_path: Path) -> None:
    repo_dir = FIXTURES_ROOT / "toy_noreqs"
    cfg = SandboxConfig(runs_root=tmp_path / "runs", timeout_seconds=60.0)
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
