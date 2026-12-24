"""Offline tests for opt-in added dependencies in Stage 2 runner and cache."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mesh.contracts import Claim, RepoRef, RunConfig, VerdictKind
from mesh.runner.cache import compute_cache_key
from mesh.runner.checkout import CheckoutResult
from mesh.runner.claim_runner import SandboxClaimRunner
from mesh.runner.envdetect import InstallPlan, detect_env
from mesh.runner.sandbox import SandboxResult, _build_phase_a_script, build_sandbox_plan


def _base_plan(added_dependencies: tuple[str, ...] = ()) -> InstallPlan:
    return InstallPlan(
        strategy="requirements",
        detected_files=("requirements.txt",),
        primary_file="requirements.txt",
        python_version="3.10",
        base_image="python:3.10-slim",
        python_requires=None,
        unsupported_python=False,
        dependencies=("numpy==2.2.6",),
        install_commands=(("pip", "install", "--no-cache-dir", "-r", "requirements.txt"),),
        added_dependencies=added_dependencies,
    )


def _sample_claim() -> Claim:
    return Claim.model_validate(
        {
            "schema_version": "1.0",
            "claim_id": "arxiv:2401.01234v2#tab1.r1.c1",
            "paper_ref": {
                "table": "Table 1",
                "row_label": "Model",
                "column_label": "Acc",
                "cell_text": "80.0%",
                "cell_unit": "percent",
            },
            "dataset": "digits",
            "metric": "accuracy",
            "reported": 0.80,
            "reported_resolution": 0.001,
            "tolerance": {"mode": "abs", "value": 0.01},
            "entry": {
                "argv": ["python", "eval.py"],
                "cwd": ".",
                "timeout_s": 60,
                "seed": 42,
                "deterministic": True,
                "output": {"kind": "regex", "pattern": r"Accuracy:\s*([0-9.]+)"},
            },
            "needs": {"gpu": False, "artifacts": []},
            "provenance": {
                "model": "test-model",
                "prompt_hash": "0",
                "confidence": 0.95,
            },
        }
    )


def test_phase_a_script_and_cache_key_unchanged_without_additions(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("numpy==2.2.6\n", encoding="utf-8")

    plan_off = _base_plan()
    script_off = _build_phase_a_script(plan_off, ())
    assert "added_dependencies" not in script_off
    compile(script_off, "<phase_a_off>", "exec")

    key_off, inputs_off = compute_cache_key(
        repo_dir=repo,
        install_plan=plan_off,
        base_image="python:3.10-slim",
        base_image_digest="sha256:abc",
        repo_revision="a" * 40,
        repo_source="https://github.com/org/repo",
        platform_tag="linux/amd64",
    )
    assert "added_dependencies" not in inputs_off.to_canonical_dict()

    plan_on = _base_plan(("scipy==1.15.3",))
    script_on = _build_phase_a_script(plan_on, ())
    assert "added_dependencies" in script_on
    assert ".mesh_declared_constraints.txt" in script_on
    assert "after_freeze" in script_on
    compile(script_on, "<phase_a_on>", "exec")

    key_on, inputs_on = compute_cache_key(
        repo_dir=repo,
        install_plan=plan_on,
        base_image="python:3.10-slim",
        base_image_digest="sha256:abc",
        repo_revision="a" * 40,
        repo_source="https://github.com/org/repo",
        platform_tag="linux/amd64",
    )
    assert inputs_on.to_canonical_dict()["added_dependencies"] == ["scipy==1.15.3"]
    assert key_on != key_off

    key_other, _ = compute_cache_key(
        repo_dir=repo,
        install_plan=_base_plan(("scipy==1.15.3", "tqdm==4.67.1")),
        base_image="python:3.10-slim",
        base_image_digest="sha256:abc",
        repo_revision="a" * 40,
        repo_source="https://github.com/org/repo",
        platform_tag="linux/amd64",
    )
    assert key_other != key_on
    assert key_other != key_off


def _sample_run_config(tmp_path: Path) -> RunConfig:
    return RunConfig(
        timeout_s=60,
        n_runs=1,
        cache_dir=str(tmp_path / "cache"),
        max_cpus=2.0,
        max_mem_mb=1024,
        pids_limit=256,
        allowlist_hosts=["pypi.org", "files.pythonhosted.org"],
    )


def test_claim_runner_rejects_conflicting_added_dependency_before_sandbox(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("numpy==2.2.6\n", encoding="utf-8")
    (repo / "eval.py").write_text("print('Accuracy: 0.80')\n", encoding="utf-8")

    sandbox_called = False

    def fake_checkout(*_args: Any, **_kwargs: Any) -> CheckoutResult:
        return CheckoutResult(
            repo_dir=repo,
            commit_sha="a" * 40,
            source="https://github.com/org/repo",
            size_bytes=100,
            submodules_enabled=False,
        )

    def fake_sandbox(*_args: Any, **_kwargs: Any) -> SandboxResult:
        nonlocal sandbox_called
        sandbox_called = True
        raise AssertionError("Sandbox must not be called on declared dependency conflict")

    runner = SandboxClaimRunner(checkout_fn=fake_checkout, sandbox_fn=fake_sandbox)
    runner.configure_job(
        RepoRef(url="https://github.com/org/repo", commit="a" * 40),
        "job-conflict",
        tmp_path / "runs",
        added_dependencies=["NumPy==1.26.4"],
    )
    verdict = runner.run(_sample_claim(), run_config=_sample_run_config(tmp_path))
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.traceback is not None
    assert "conflicts with declared" in verdict.traceback.lower()
    assert not sandbox_called


def test_claim_runner_passes_added_deps_and_records_installed_versions(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("numpy==2.2.6\n", encoding="utf-8")
    (repo / "eval.py").write_text("print('Accuracy: 0.80')\n", encoding="utf-8")

    seen_added: list[tuple[str, ...]] = []

    def fake_checkout(*_args: Any, **_kwargs: Any) -> CheckoutResult:
        return CheckoutResult(
            repo_dir=repo,
            commit_sha="a" * 40,
            source="https://github.com/org/repo",
            size_bytes=100,
            submodules_enabled=False,
        )

    def fake_sandbox(*_args: Any, **kwargs: Any) -> SandboxResult:
        plan: InstallPlan = kwargs["install_plan"]
        seen_added.append(plan.added_dependencies)
        out_dir = tmp_path / "out"
        out_dir.mkdir(exist_ok=True)
        stdout = out_dir / "stdout.txt"
        stderr = out_dir / "stderr.txt"
        stdout.write_text("Accuracy: 0.80\n", encoding="utf-8")
        stderr.write_text("", encoding="utf-8")
        sandbox_plan = build_sandbox_plan(
            repo,
            ["python", "eval.py"],
            job_id="job-add",
            claim="c1",
            install_plan=plan,
        )
        return SandboxResult(
            job_id="job-add",
            claim="c1",
            attempt=0,
            exit_code=0,
            timed_out=False,
            output_limit_exceeded=False,
            failure_reason=None,
            wall_time_seconds=0.5,
            phase_a_wall_time_seconds=1.0,
            peak_memory_bytes=1024 * 1024,
            stdout_path=stdout,
            stderr_path=stderr,
            phase_a_stdout_path=stdout,
            phase_a_stderr_path=stderr,
            status_path=out_dir / "status.json",
            pip_freeze_path=out_dir / "freeze.txt",
            artifact_hashes_path=out_dir / "hashes.json",
            stdout_bytes=15,
            stderr_bytes=0,
            stdout_truncated=False,
            stderr_truncated=False,
            pip_freeze=("numpy==2.2.6", "scipy==1.15.3"),
            artifact_hashes={},
            install_plan=plan,
            plan=sandbox_plan,
        )

    runner = SandboxClaimRunner(
        checkout_fn=fake_checkout,
        detect_env_fn=detect_env,
        sandbox_fn=fake_sandbox,
    )
    runner.configure_job(
        RepoRef(url="https://github.com/org/repo", commit="a" * 40),
        "job-add",
        tmp_path / "runs",
        added_dependencies=["scipy==1.15.3"],
    )
    verdict = runner.run(_sample_claim(), run_config=_sample_run_config(tmp_path))
    assert seen_added == [("scipy==1.15.3",)]
    assert verdict.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert verdict.env.packages["scipy"] == "1.15.3"
