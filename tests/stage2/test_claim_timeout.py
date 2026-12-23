"""Offline tests ensuring SandboxClaimRunner enforces min(claim.timeout_s, run_config.timeout_s)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from mesh.contracts import (
    ClaimsFile,
    ReasonCode,
    RunConfig,
    VerdictKind,
)
from mesh.runner import (
    DEFAULT_PHASE_A_TIMEOUT_SECONDS,
    ArtifactSpec,
    CheckoutResult,
    InstallPlan,
    SandboxClaimRunner,
    SandboxConfig,
    SandboxResult,
    build_sandbox_plan,
)

FIXTURES_CLAIMS_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "claims.json"


def _load_fixture_claims() -> ClaimsFile:
    return ClaimsFile.model_validate_json(FIXTURES_CLAIMS_PATH.read_text(encoding="utf-8"))


def _fake_install_plan() -> InstallPlan:
    return InstallPlan(
        strategy="requirements",
        detected_files=("requirements.txt",),
        primary_file="requirements.txt",
        python_version="3.11",
        base_image="python:3.11-slim",
        python_requires=None,
        unsupported_python=False,
        dependencies=(),
        install_commands=(),
    )


def _make_fake_sandbox_fn(
    captured_configs: list[SandboxConfig],
    *,
    timed_out: bool = False,
) -> Any:
    def _sandbox_fn(
        repo_dir: Path,
        argv: Sequence[str],
        *,
        job_id: str,
        claim: str,
        attempt: int,
        artifacts: Sequence[ArtifactSpec],
        config: SandboxConfig,
        install_plan: InstallPlan,
    ) -> SandboxResult:
        captured_configs.append(config)
        run_dir = config.runs_root / job_id / "runs" / claim / str(attempt)
        run_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = run_dir / "stdout.txt"
        stderr_path = run_dir / "stderr.txt"
        pa_stdout_path = run_dir / "phase_a_stdout.txt"
        pa_stderr_path = run_dir / "phase_a_stderr.txt"
        status_path = run_dir / "status.json"
        pip_freeze_path = run_dir / "pip_freeze.txt"
        artifact_hashes_path = run_dir / "artifact_hashes.json"

        stdout_bytes = b"" if timed_out else b"Test acc: 0.912\n"
        stderr_bytes = b"timed out\n" if timed_out else b""
        stdout_path.write_bytes(stdout_bytes)
        stderr_path.write_bytes(stderr_bytes)
        pa_stdout_path.write_text("", encoding="utf-8")
        pa_stderr_path.write_text("", encoding="utf-8")
        status_path.write_text("{}", encoding="utf-8")
        pip_freeze_path.write_text("", encoding="utf-8")
        artifact_hashes_path.write_text("{}\n", encoding="utf-8")

        plan = build_sandbox_plan(
            repo_dir,
            argv,
            job_id=job_id,
            claim=claim,
            attempt=attempt,
            artifacts=artifacts,
            config=config,
            install_plan=install_plan,
        )
        return SandboxResult(
            job_id=job_id,
            claim=claim,
            attempt=attempt,
            exit_code=137 if timed_out else 0,
            timed_out=timed_out,
            output_limit_exceeded=False,
            failure_reason="timeout" if timed_out else None,
            wall_time_seconds=config.timeout_seconds if timed_out else 0.2,
            phase_a_wall_time_seconds=0.0,
            peak_memory_bytes=1024,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            phase_a_stdout_path=pa_stdout_path,
            phase_a_stderr_path=pa_stderr_path,
            status_path=status_path,
            pip_freeze_path=pip_freeze_path,
            artifact_hashes_path=artifact_hashes_path,
            stdout_bytes=len(stdout_bytes),
            stderr_bytes=len(stderr_bytes),
            stdout_truncated=False,
            stderr_truncated=False,
            pip_freeze=(),
            artifact_hashes={},
            install_plan=install_plan,
            plan=plan,
            image_digest="sha256:fake",
        )

    return _sandbox_fn


def _make_runner(tmp_path: Path, claims: ClaimsFile, sandbox_fn: Any) -> SandboxClaimRunner:
    def _checkout_fn(source: str | Path, commit_sha: str, dest_dir: str | Path) -> CheckoutResult:
        repo_dir = Path(dest_dir)
        repo_dir.mkdir(parents=True, exist_ok=True)
        (repo_dir / "eval.py").write_text("print('Test acc: 0.912')\n", encoding="utf-8")
        return CheckoutResult(
            repo_dir=repo_dir,
            commit_sha=commit_sha,
            source=str(source),
            size_bytes=25,
            submodules_enabled=False,
        )

    return SandboxClaimRunner(
        repo=claims.repo,
        job_id="timeout-test",
        runs_root=tmp_path / "runs",
        checkout_fn=_checkout_fn,
        detect_env_fn=lambda _dir: _fake_install_plan(),
        sandbox_fn=sandbox_fn,
    )


@pytest.mark.parametrize(
    ("claim_timeout_s", "run_timeout_s", "expected_timeout_s"),
    [
        (5, 600, 5.0),  # claim limit smaller -> clamped down to claim limit
        (900, 120, 120.0),  # run limit smaller -> claim cannot raise limit
        (60, 60, 60.0),  # equal limits -> unchanged
    ],
)
def test_phase_b_timeout_uses_minimum_and_preserves_phase_a(
    tmp_path: Path,
    claim_timeout_s: int,
    run_timeout_s: int,
    expected_timeout_s: float,
) -> None:
    claims = _load_fixture_claims()
    claim = claims.claims[0].model_copy(
        update={
            "entry": claims.claims[0].entry.model_copy(update={"timeout_s": claim_timeout_s}),
            "needs": claims.claims[0].needs.model_copy(update={"artifacts": []}),
        }
    )
    run_config = RunConfig(
        timeout_s=run_timeout_s,
        n_runs=1,
        cache_dir=str(tmp_path / "cache"),
        max_cpus=1.0,
        max_mem_mb=512,
        pids_limit=64,
        allowlist_hosts=[],
        offline_phase_b=True,
    )

    captured: list[SandboxConfig] = []
    runner = _make_runner(tmp_path, claims, _make_fake_sandbox_fn(captured))
    verdict = runner.run(claim, run_config)

    assert len(captured) == 1
    assert captured[0].timeout_seconds == expected_timeout_s
    assert captured[0].phase_a_timeout_seconds == DEFAULT_PHASE_A_TIMEOUT_SECONDS
    assert verdict.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE


def test_repeated_runs_all_use_clamped_claim_timeout_and_timeout_verdict(tmp_path: Path) -> None:
    claims = _load_fixture_claims()
    claim = claims.claims[0].model_copy(
        update={
            "entry": claims.claims[0].entry.model_copy(
                update={"timeout_s": 5, "deterministic": False}
            ),
            "needs": claims.claims[0].needs.model_copy(update={"artifacts": []}),
        }
    )
    run_config = RunConfig(
        timeout_s=600,
        n_runs=3,
        cache_dir=str(tmp_path / "cache"),
        max_cpus=1.0,
        max_mem_mb=512,
        pids_limit=64,
        allowlist_hosts=[],
        offline_phase_b=True,
    )

    captured: list[SandboxConfig] = []
    runner = _make_runner(tmp_path, claims, _make_fake_sandbox_fn(captured, timed_out=True))
    verdict = runner.run(claim, run_config)

    assert len(captured) == 3
    assert [cfg.timeout_seconds for cfg in captured] == [5.0, 5.0, 5.0]
    assert all(cfg.phase_a_timeout_seconds == DEFAULT_PHASE_A_TIMEOUT_SECONDS for cfg in captured)
    assert verdict.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert verdict.reason_code == ReasonCode.TIMEOUT
