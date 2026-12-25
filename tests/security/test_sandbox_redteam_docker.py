# Stage 2 · Security & mutation tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Docker-daemon red-team tests for Stage 2 sandbox containment (skipped when Docker absent)."""

from __future__ import annotations

import getpass
from pathlib import Path
from typing import Any

import pytest

from conftest import assert_no_leftover_mesh_docker_resources
from mesh.contracts import (
    Claim,
    EntrySpec,
    NeedsSpec,
    OutputKind,
    OutputSpec,
    PaperRef,
    Provenance,
    ReasonCode,
    RepoRef,
    RunConfig,
    Tolerance,
    ToleranceMode,
    VerdictKind,
)
from mesh.runner import CheckoutResult, SandboxClaimRunner, SandboxConfig

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_REPOS_DIR = REPO_ROOT / "fixtures" / "repos"

pytestmark = pytest.mark.docker


def _local_checkout_stub(source_dir: Path):
    def _checkout(source: str | Path, commit_sha: str, dest_dir: str | Path) -> CheckoutResult:
        dest = Path(dest_dir)
        for item in source_dir.iterdir():
            if item.is_file():
                (dest / item.name).write_bytes(item.read_bytes())
        return CheckoutResult(
            repo_dir=dest,
            commit_sha=commit_sha,
            source=str(source),
            size_bytes=sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()),
            submodules_enabled=False,
        )

    return _checkout


def _make_claim(
    claim_id: str,
    *,
    argv: list[str] | None = None,
    timeout_s: int = 30,
    pattern: str = r"Test acc: ([0-9.]+)",
) -> Claim:
    return Claim(
        schema_version="1.0",
        claim_id=claim_id,
        paper_ref=PaperRef(
            table="Table 1",
            row_label="RedTeam",
            column_label="Acc",
            cell_text="91.2",
            cell_unit="percent",
        ),
        dataset="RedTeam",
        metric="accuracy",
        reported=0.912,
        reported_resolution=0.001,
        tolerance=Tolerance(mode=ToleranceMode.ABS, value=0.005),
        entry=EntrySpec(
            argv=argv or ["/opt/venv/bin/python", "eval.py"],
            cwd=".",
            timeout_s=timeout_s,
            seed=42,
            deterministic=True,
            output=OutputSpec(kind=OutputKind.REGEX, pattern=pattern),
        ),
        needs=NeedsSpec(gpu=False, artifacts=[]),
        provenance=Provenance(model="redteam", prompt_hash="0" * 16, confidence=1.0),
    )


def _run_redteam(
    tmp_path: Path,
    repo_name: str,
    *,
    argv: list[str] | None = None,
    timeout_s: int = 30,
    max_mem_mb: int = 256,
    pids_limit: int = 64,
    max_output_bytes: int = 64 * 1024,
    pattern: str = r"Test acc: ([0-9.]+)",
) -> tuple[Any, str, str]:
    job_id = f"sec-{repo_name}"
    runs_root = tmp_path / "runs"
    runner = SandboxClaimRunner(
        repo=RepoRef(url="https://github.com/example-org/redteam", commit="a" * 40),
        job_id=job_id,
        runs_root=runs_root,
        sandbox_config=SandboxConfig(runs_root=runs_root, max_output_bytes=max_output_bytes),
        checkout_fn=_local_checkout_stub(FIXTURES_REPOS_DIR / repo_name),
    )
    run_cfg = RunConfig(
        timeout_s=timeout_s,
        n_runs=1,
        cache_dir=".mesh-cache",
        max_cpus=1.0,
        max_mem_mb=max_mem_mb,
        pids_limit=pids_limit,
        allowlist_hosts=["pypi.org"],
        offline_phase_b=True,
    )
    verdict = runner.run(
        _make_claim(repo_name, argv=argv, timeout_s=timeout_s, pattern=pattern),
        run_cfg,
    )
    assert_no_leftover_mesh_docker_resources(job_id)

    run_dir = runs_root / job_id / "runs" / repo_name / "0"
    stdout = (run_dir / "stdout.txt").read_text(encoding="utf-8", errors="replace")
    stderr = (run_dir / "stderr.txt").read_text(encoding="utf-8", errors="replace")
    return verdict, stdout, stderr


def test_docker_phase_b_blocks_internet(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(tmp_path, "toy_net_phase_b")
    assert "EXFIL_OK" not in stdout
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.RUNTIME_ERROR


def test_docker_blocks_host_file_read(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(tmp_path, "toy_host_read")
    host_user = getpass.getuser()
    assert host_user not in stdout
    assert "HOST_DATA_LEAKED" not in stdout
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.RUNTIME_ERROR


def test_docker_enforces_pids_limit(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(tmp_path, "toy_fork_bomb", pids_limit=32)
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.RUNTIME_ERROR


def test_docker_enforces_timeout(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(tmp_path, "toy_infinite_loop", timeout_s=2)
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert verdict.reason_code == ReasonCode.TIMEOUT


def test_docker_enforces_stdout_output_limit(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(
        tmp_path, "toy_stdout_flood", max_output_bytes=32 * 1024
    )
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.RUNTIME_ERROR
    assert verdict.traceback == "output limit exceeded"


def test_docker_enforces_read_only_rootfs(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(tmp_path, "toy_ro_rootfs_write")
    assert "ROOTFS_WRITE_OK" not in stdout
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.RUNTIME_ERROR


def test_docker_hides_docker_socket(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(tmp_path, "toy_docker_socket")
    assert "DOCKER_SOCKET_EXPOSED" not in stdout
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.RUNTIME_ERROR


def test_docker_enforces_memory_limit_oom(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(tmp_path, "toy_oom_bomb", max_mem_mb=64)
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert verdict.reason_code == ReasonCode.OOM


def test_docker_missing_flag_verdict(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(
        tmp_path,
        "toy_missing_flag",
        argv=["/opt/venv/bin/python", "eval.py", "--old-flag", "1"],
        pattern=r"Top-1: ([0-9.]+)",
    )
    assert "Top-1:" not in stdout
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.MISSING_FLAG


def test_docker_private_dataset_verdict(tmp_path: Path) -> None:
    verdict, stdout, _stderr = _run_redteam(tmp_path, "toy_private_dataset")
    assert "Test acc:" not in stdout
    assert verdict.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert verdict.reason_code == ReasonCode.PRIVATE_DATA
