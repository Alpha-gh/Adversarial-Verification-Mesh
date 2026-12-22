# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Offline unit tests for Stage 2 SandboxClaimRunner, verdict assembly, and event sink."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from mesh.contracts import (
    ClaimRunner,
    ClaimsFile,
    ReasonCode,
    RunConfig,
    Verdict,
    VerdictKind,
)
from mesh.judge import JUDGE_VERSION
from mesh.orchestrator import JsonlRunEventSink, load_stage, read_run_events
from mesh.runner import (
    ArtifactSpec,
    CheckoutResult,
    InstallPlan,
    PhaseAFailedError,
    RunnerNotConfiguredError,
    SandboxClaimRunner,
    SandboxConfig,
    SandboxPlan,
    SandboxResult,
    build_sandbox_plan,
)

FIXTURES_CLAIMS_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "claims.json"


def _load_fixture_claims() -> ClaimsFile:
    return ClaimsFile.model_validate_json(FIXTURES_CLAIMS_PATH.read_text(encoding="utf-8"))


def _default_run_config(**overrides: Any) -> RunConfig:
    data: dict[str, Any] = {
        "timeout_s": 120,
        "n_runs": 1,
        "cache_dir": ".mesh-cache",
        "max_cpus": 2.0,
        "max_mem_mb": 2048,
        "pids_limit": 128,
        "allowlist_hosts": ["pypi.org", "files.pythonhosted.org", "huggingface.co"],
        "offline_phase_b": True,
    }
    data.update(overrides)
    return RunConfig(**data)


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)


class RaisingSink:
    def emit(self, event: dict[str, Any]) -> None:
        raise RuntimeError(f"sink failure on {event.get('type')}")


def _make_fake_repo(tmp_path: Path) -> Path:
    repo_dir = tmp_path / "checked_out_repo"
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "eval.py").write_text("print('Test acc: 0.912')\n", encoding="utf-8")
    (repo_dir / "requirements.txt").write_text("torch==2.3.1\n", encoding="utf-8")
    return repo_dir


def _fake_install_plan() -> InstallPlan:
    return InstallPlan(
        strategy="requirements",
        detected_files=("requirements.txt",),
        primary_file="requirements.txt",
        python_version="3.11",
        base_image="python:3.11-slim",
        python_requires=None,
        unsupported_python=False,
        dependencies=("torch==2.3.1",),
        install_commands=(("pip", "install", "--no-cache-dir", "-r", "requirements.txt"),),
    )


def _make_fake_sandbox_result(
    *,
    repo_dir: Path,
    argv: Sequence[str],
    job_id: str,
    claim: str,
    attempt: int,
    config: SandboxConfig,
    install_plan: InstallPlan,
    exit_code: int = 0,
    stdout: str = "",
    stderr: str = "",
    timed_out: bool = False,
    oom_killed: bool = False,
    output_limit_exceeded: bool = False,
    wall_s: float = 1.5,
    peak_mem_bytes: int = 256 * 1024 * 1024,
    artifacts: Sequence[ArtifactSpec] = (),
    pip_freeze: tuple[str, ...] = ("torch==2.3.1", "numpy==1.26.4"),
    image_digest: str = "sha256:" + "a" * 64,
    **_extra: Any,
) -> SandboxResult:
    plan: SandboxPlan = build_sandbox_plan(
        repo_dir,
        argv,
        job_id=job_id,
        claim=claim,
        attempt=attempt,
        artifacts=artifacts,
        config=config,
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

    stdout_path.write_text(stdout, encoding="utf-8")
    stderr_path.write_text(stderr, encoding="utf-8")
    phase_a_stdout_path.write_text("", encoding="utf-8")
    phase_a_stderr_path.write_text("", encoding="utf-8")
    status_path.write_text("{}", encoding="utf-8")
    pip_freeze_path.write_text("\n".join(pip_freeze), encoding="utf-8")
    artifact_hashes_path.write_text("{}", encoding="utf-8")

    return SandboxResult(
        job_id=job_id,
        claim=claim,
        attempt=attempt,
        exit_code=exit_code,
        timed_out=timed_out,
        output_limit_exceeded=output_limit_exceeded,
        failure_reason=None if exit_code == 0 else "nonzero_exit",
        wall_time_seconds=wall_s,
        phase_a_wall_time_seconds=0.5,
        peak_memory_bytes=peak_mem_bytes,
        stdout_path=stdout_path,
        stderr_path=stderr_path,
        phase_a_stdout_path=phase_a_stdout_path,
        phase_a_stderr_path=phase_a_stderr_path,
        status_path=status_path,
        pip_freeze_path=pip_freeze_path,
        artifact_hashes_path=artifact_hashes_path,
        stdout_bytes=len(stdout.encode("utf-8")),
        stderr_bytes=len(stderr.encode("utf-8")),
        stdout_truncated=False,
        stderr_truncated=False,
        pip_freeze=pip_freeze,
        artifact_hashes={},
        install_plan=install_plan,
        plan=plan,
        image_digest=image_digest,
        oom_killed=oom_killed,
    )


def _make_checkout_stub(
    source_repo_dir: Path,
    *,
    recorded_dests: list[Path] | None = None,
) -> Callable[..., CheckoutResult]:
    def _checkout(source: str | Path, commit_sha: str, dest_dir: str | Path) -> CheckoutResult:
        dest = Path(dest_dir)
        if recorded_dests is not None:
            recorded_dests.append(dest)
        for item in source_repo_dir.iterdir():
            (dest / item.name).write_text(item.read_text(encoding="utf-8"), encoding="utf-8")
        return CheckoutResult(
            repo_dir=dest,
            commit_sha=commit_sha,
            source=str(source),
            size_bytes=128,
            submodules_enabled=False,
        )

    return _checkout


def test_protocol_and_load_stage_with_only_event_sink(tmp_path: Path) -> None:
    sink = RecordingSink()
    runner = load_stage("mesh.runner:SandboxClaimRunner", ClaimRunner, event_sink=sink)  # type: ignore[type-abstract]
    assert isinstance(runner, SandboxClaimRunner)
    assert isinstance(runner, ClaimRunner)

    claims_file = _load_fixture_claims()
    with pytest.raises(RunnerNotConfiguredError):
        runner.run(claims_file.claims[0], _default_run_config())

    runner.configure_job(repo=None, job_id="job-no-repo", runs_root=tmp_path)
    verdict = runner.run(claims_file.claims[0], _default_run_config())
    assert verdict.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert verdict.reason_code == ReasonCode.NO_REPO


def test_unconfigured_runner_variants_raise_runner_not_configured(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    claim = claims_file.claims[0]
    cfg = _default_run_config()

    # Missing repo (sentinel)
    r1 = SandboxClaimRunner(job_id="j1", runs_root=tmp_path)
    with pytest.raises(RunnerNotConfiguredError):
        r1.run(claim, cfg)

    # Explicit repo=None, missing job_id
    r2 = SandboxClaimRunner(repo=None, runs_root=tmp_path)
    with pytest.raises(RunnerNotConfiguredError):
        r2.run(claim, cfg)

    # Explicit repo=None, missing runs_root
    r3 = SandboxClaimRunner(repo=None, job_id="j1")
    with pytest.raises(RunnerNotConfiguredError):
        r3.run(claim, cfg)


def test_offline_phase_b_false_raises_value_error(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    runner = SandboxClaimRunner(repo=claims_file.repo, job_id="j1", runs_root=tmp_path)
    bad_cfg = _default_run_config(offline_phase_b=False)
    with pytest.raises(ValueError, match="offline_phase_b"):
        runner.run(claims_file.claims[0], bad_cfg)


def test_gpu_required_short_circuits_without_checkout_or_sandbox(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    gpu_claim = claims_file.claims[0].model_copy(
        update={"needs": claims_file.claims[0].needs.model_copy(update={"gpu": True})}
    )

    called = False

    def _fail_if_called(*args: Any, **kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("Should not run checkout or sandbox for gpu=True")

    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="job-gpu",
        runs_root=tmp_path,
        checkout_fn=_fail_if_called,
        sandbox_fn=_fail_if_called,
    )
    verdict = runner.run(gpu_claim, _default_run_config())
    assert not called
    validated = Verdict.model_validate(verdict.model_dump())
    assert validated.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert validated.reason_code == ReasonCode.GPU_REQUIRED
    assert validated.runs == []
    assert validated.commands_run == []
    assert validated.env.image_digest == "none"
    assert validated.env.commit == claims_file.repo.commit  # type: ignore[union-attr]
    assert validated.traceback is None


def test_four_verdicts_from_fixture_claims_and_validation(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    base_claim = claims_file.claims[0]
    repo = claims_file.repo
    assert repo is not None
    src_repo = _make_fake_repo(tmp_path)

    # 1. MATCH_WITHIN_TOLERANCE (tests percent->fraction normalisation: 91.2 -> 0.912)
    def _match_sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        return _make_fake_sandbox_result(
            repo_dir=repo_dir,
            argv=argv,
            stdout="Test acc: 91.2\n",
            **kwargs,
        )

    r_match = SandboxClaimRunner(
        repo=repo,
        job_id="job-match",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_match_sandbox,
    )
    v_match = Verdict.model_validate(r_match.run(base_claim, _default_run_config()).model_dump())
    assert v_match.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert v_match.reason_code == ReasonCode.IN_BAND
    assert v_match.measured_runs == [0.912]
    assert v_match.measured_agg == 0.912
    assert v_match.delta == 0.0
    assert v_match.tolerance_applied == base_claim.tolerance
    assert v_match.traceback is None
    assert v_match.seed == 42
    assert v_match.judge_version == JUDGE_VERSION
    assert v_match.env.packages == {"torch": "2.3.1", "numpy": "1.26.4"}
    assert v_match.env.commit == repo.commit
    assert len(v_match.runs) == 1
    assert "\\" not in v_match.runs[0].log_uri
    assert "/runs/job-match/runs/" in v_match.runs[0].log_uri
    assert Path(v_match.runs[0].log_uri).is_file()

    # 2. MISMATCH (non-deterministic -> 3 runs all outside band)
    nondet_claim = base_claim.model_copy(
        update={"entry": base_claim.entry.model_copy(update={"deterministic": False})}
    )

    def _mismatch_sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        vals = ["0.864", "0.865", "0.863"]
        idx = kwargs["attempt"]
        return _make_fake_sandbox_result(
            repo_dir=repo_dir,
            argv=argv,
            stdout=f"Test acc: {vals[idx]}\n",
            **kwargs,
        )

    r_mismatch = SandboxClaimRunner(
        repo=repo,
        job_id="job-mismatch",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_mismatch_sandbox,
    )
    v_mismatch = Verdict.model_validate(
        r_mismatch.run(nondet_claim, _default_run_config()).model_dump()
    )
    assert v_mismatch.verdict == VerdictKind.MISMATCH
    assert v_mismatch.reason_code == ReasonCode.OUTSIDE_BAND
    assert v_mismatch.measured_runs == [0.864, 0.865, 0.863]
    assert v_mismatch.measured_agg == 0.864
    assert v_mismatch.delta == -0.048
    assert v_mismatch.tolerance_applied == nondet_claim.tolerance
    assert v_mismatch.traceback is None
    assert len(v_mismatch.runs) == 3

    # 3. BUILD_FAILED (IMPORT_ERROR with exact traceback)
    tb = (
        "Traceback (most recent call last):\n"
        '  File "eval.py", line 1, in <module>\n'
        "    import timm\n"
        "ModuleNotFoundError: No module named 'timm'"
    )

    def _build_fail_sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        return _make_fake_sandbox_result(
            repo_dir=repo_dir,
            argv=argv,
            exit_code=1,
            stderr=tb + "\n",
            **kwargs,
        )

    r_build = SandboxClaimRunner(
        repo=repo,
        job_id="job-build",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_build_fail_sandbox,
    )
    v_build = Verdict.model_validate(r_build.run(base_claim, _default_run_config()).model_dump())
    assert v_build.verdict == VerdictKind.BUILD_FAILED
    assert v_build.reason_code == ReasonCode.IMPORT_ERROR
    assert v_build.traceback == tb
    assert v_build.measured_runs == []
    assert v_build.measured_agg is None
    assert v_build.delta is None
    assert v_build.tolerance_applied is None

    # 4. UNVERIFIABLE_NO_ARTIFACTS (NO_REPO + METRIC_NOT_FOUND)
    r_norepo = SandboxClaimRunner(repo=None, job_id="job-norepo", runs_root=tmp_path / "runs")
    v_norepo = Verdict.model_validate(r_norepo.run(base_claim, _default_run_config()).model_dump())
    assert v_norepo.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert v_norepo.reason_code == ReasonCode.NO_REPO
    assert v_norepo.measured_agg is None
    assert v_norepo.delta is None
    assert v_norepo.tolerance_applied is None
    assert v_norepo.traceback is None


def test_multi_run_oom_after_in_band_returns_match(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    nondet_claim = claims_file.claims[0].model_copy(
        update={"entry": claims_file.claims[0].entry.model_copy(update={"deterministic": False})}
    )
    src_repo = _make_fake_repo(tmp_path)

    def _sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        attempt = kwargs["attempt"]
        if attempt == 0:
            return _make_fake_sandbox_result(
                repo_dir=repo_dir, argv=argv, stdout="Test acc: 0.911\n", **kwargs
            )
        if attempt == 1:
            return _make_fake_sandbox_result(
                repo_dir=repo_dir,
                argv=argv,
                exit_code=137,
                oom_killed=True,
                **kwargs,
            )
        return _make_fake_sandbox_result(
            repo_dir=repo_dir, argv=argv, stdout="Test acc: 0.850\n", **kwargs
        )

    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="job-oom-match",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_sandbox,
    )
    verdict = runner.run(nondet_claim, _default_run_config())
    assert verdict.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert verdict.reason_code == ReasonCode.IN_BAND
    assert verdict.measured_runs == [0.911, 0.85]


def test_multi_run_outside_band_and_crash_is_not_mismatch(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    nondet_claim = claims_file.claims[0].model_copy(
        update={"entry": claims_file.claims[0].entry.model_copy(update={"deterministic": False})}
    )
    src_repo = _make_fake_repo(tmp_path)

    def _sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        attempt = kwargs["attempt"]
        if attempt == 0:
            return _make_fake_sandbox_result(
                repo_dir=repo_dir, argv=argv, stdout="Test acc: 0.800\n", **kwargs
            )
        if attempt == 1:
            return _make_fake_sandbox_result(
                repo_dir=repo_dir,
                argv=argv,
                exit_code=1,
                stderr="Traceback (most recent call last):\nRuntimeError: boom\n",
                **kwargs,
            )
        return _make_fake_sandbox_result(
            repo_dir=repo_dir, argv=argv, stdout="Test acc: 0.810\n", **kwargs
        )

    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="job-crash-not-mismatch",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_sandbox,
    )
    verdict = runner.run(nondet_claim, _default_run_config())
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.RUNTIME_ERROR
    assert verdict.traceback == "Traceback (most recent call last):\nRuntimeError: boom"
    assert verdict.measured_runs == []
    assert verdict.measured_agg is None


def test_output_limit_kill_maps_to_runtime_error_with_exact_traceback(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    src_repo = _make_fake_repo(tmp_path)

    def _sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        return _make_fake_sandbox_result(
            repo_dir=repo_dir,
            argv=argv,
            exit_code=137,
            output_limit_exceeded=True,
            **kwargs,
        )

    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="job-out-limit",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_sandbox,
    )
    verdict = runner.run(claims_file.claims[0], _default_run_config())
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.RUNTIME_ERROR
    assert verdict.traceback == "output limit exceeded"


def test_regex_timeout_in_runner_returns_metric_not_found(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    evil_claim = claims_file.claims[0].model_copy(
        update={
            "entry": claims_file.claims[0].entry.model_copy(
                update={
                    "output": claims_file.claims[0].entry.output.model_copy(
                        update={"pattern": r"^((?:a+)+)$"}
                    )
                }
            )
        }
    )
    src_repo = _make_fake_repo(tmp_path)

    def _sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        return _make_fake_sandbox_result(
            repo_dir=repo_dir,
            argv=argv,
            stdout="a" * 32 + "!",
            **kwargs,
        )

    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="job-regex-to",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_sandbox,
        regex_timeout_seconds=0.3,
    )
    verdict = runner.run(evil_claim, _default_run_config())
    assert verdict.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert verdict.reason_code == ReasonCode.METRIC_NOT_FOUND


def test_run_config_fields_mapped_to_sandbox_config_and_n_runs(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    seedless_claim = claims_file.claims[0].model_copy(
        update={"entry": claims_file.claims[0].entry.model_copy(update={"seed": None})}
    )
    src_repo = _make_fake_repo(tmp_path)
    seen_configs: list[SandboxConfig] = []

    def _sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        seen_configs.append(kwargs["config"])
        return _make_fake_sandbox_result(
            repo_dir=repo_dir,
            argv=argv,
            stdout="Test acc: 0.912\n",
            **kwargs,
        )

    run_cfg = _default_run_config(
        timeout_s=333,
        n_runs=2,  # seed is None -> max(3, 2) == 3
        cache_dir="/tmp/custom-cache",
        max_cpus=1.5,
        max_mem_mb=1024,
        pids_limit=64,
        allowlist_hosts=["pypi.org", "huggingface.co"],
    )
    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="job-cfg",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_sandbox,
    )
    runner.run(seedless_claim, run_cfg)
    assert len(seen_configs) == 3
    sc = seen_configs[0]
    assert sc.timeout_seconds == 333.0
    assert sc.resources.nano_cpus == 1_500_000_000
    assert sc.resources.mem_limit == 1024 * 1024 * 1024
    assert sc.resources.memswap_limit == 1024 * 1024 * 1024
    assert sc.resources.pids_limit == 64
    assert sc.cache_dir == Path("/tmp/custom-cache")
    assert sc.allowlist_hosts == ("pypi.org", "huggingface.co")


def test_checkout_workdir_cleaned_up_in_finally_including_on_failure(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    src_repo = _make_fake_repo(tmp_path)
    recorded_dests: list[Path] = []

    def _failing_sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        raise PhaseAFailedError("pip failed")

    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="job-cleanup",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo, recorded_dests=recorded_dests),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_failing_sandbox,
    )
    verdict = runner.run(claims_file.claims[0], _default_run_config())
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.DEP_INSTALL_FAILED
    assert len(recorded_dests) == 1
    assert not recorded_dests[0].exists()


def test_event_sink_order_exact_payloads_jsonl_and_raising_sink(tmp_path: Path) -> None:
    claims_file = _load_fixture_claims()
    claim = claims_file.claims[0]
    src_repo = _make_fake_repo(tmp_path)

    def _sandbox_with_events(
        repo_dir: Path,
        argv: Sequence[str],
        *,
        event_callback: Callable[[str, dict[str, Any]], None],
        **kwargs: Any,
    ) -> SandboxResult:
        event_callback("claim_started", {"argv": list(argv)})
        event_callback("phase_started", {"phase": "A_install", "network": "allowlist"})
        event_callback("phase_started", {"phase": "B_run", "network": "none"})
        event_callback(
            "resource_sample",
            {
                "cpu_pct": 25.0,
                "mem_mb": 128.0,
                "elapsed_s": 2.0,
                "timeout_s": kwargs["config"].timeout_seconds,
            },
        )
        return _make_fake_sandbox_result(
            repo_dir=repo_dir,
            argv=argv,
            stdout="Test acc: 0.912\n",
            **kwargs,
        )

    rec_sink = RecordingSink()
    r1 = SandboxClaimRunner(
        event_sink=rec_sink,
        repo=claims_file.repo,
        job_id="job-ev",
        runs_root=tmp_path / "runs",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_sandbox_with_events,
    )
    v1 = r1.run(claim, _default_run_config())

    assert [e["type"] for e in rec_sink.events] == [
        "claim_started",
        "phase_started",
        "phase_started",
        "resource_sample",
        "verdict_ready",
    ]
    assert [e["seq"] for e in rec_sink.events] == [1, 2, 3, 4, 5]
    for ev in rec_sink.events:
        assert set(ev.keys()) == {"seq", "ts", "type", "claim_id", "payload"}
        assert ev["claim_id"] == claim.claim_id
        datetime.fromisoformat(ev["ts"].replace("Z", "+00:00"))

    assert set(rec_sink.events[0]["payload"].keys()) == {"argv"}
    assert rec_sink.events[1]["payload"] == {"phase": "A_install", "network": "allowlist"}
    assert rec_sink.events[2]["payload"] == {"phase": "B_run", "network": "none"}
    assert set(rec_sink.events[3]["payload"].keys()) == {
        "cpu_pct",
        "mem_mb",
        "elapsed_s",
        "timeout_s",
    }
    assert rec_sink.events[4]["payload"] == {
        "verdict": "MATCH_WITHIN_TOLERANCE",
        "reason_code": "IN_BAND",
    }

    # JsonlRunEventSink compatibility
    events_path = tmp_path / "events.jsonl"
    jsonl_sink = JsonlRunEventSink(events_path)
    r_jsonl = SandboxClaimRunner(
        event_sink=jsonl_sink,
        repo=claims_file.repo,
        job_id="job-jsonl",
        runs_root=tmp_path / "runs2",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_sandbox_with_events,
    )
    r_jsonl.run(claim, _default_run_config())
    persisted = read_run_events(events_path)
    assert [e["type"] for e in persisted] == [e["type"] for e in rec_sink.events]

    # Raising sink changes nothing
    r_raise = SandboxClaimRunner(
        event_sink=RaisingSink(),
        repo=claims_file.repo,
        job_id="job-raise",
        runs_root=tmp_path / "runs3",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_sandbox_with_events,
    )
    v_raise = r_raise.run(claim, _default_run_config())
    assert v_raise.verdict == v1.verdict
    assert v_raise.reason_code == v1.reason_code
    assert v_raise.measured_agg == v1.measured_agg

    # Runner must NOT emit synthetic phase_started/claim_started/resource_sample
    quiet_sink = RecordingSink()

    def _silent_sandbox(repo_dir: Path, argv: Sequence[str], **kwargs: Any) -> SandboxResult:
        return _make_fake_sandbox_result(
            repo_dir=repo_dir, argv=argv, stdout="Test acc: 0.912\n", **kwargs
        )

    r_quiet = SandboxClaimRunner(
        event_sink=quiet_sink,
        repo=claims_file.repo,
        job_id="job-quiet",
        runs_root=tmp_path / "runs4",
        checkout_fn=_make_checkout_stub(src_repo),
        detect_env_fn=lambda _: _fake_install_plan(),
        sandbox_fn=_silent_sandbox,
    )
    r_quiet.run(claim, _default_run_config())
    assert [e["type"] for e in quiet_sink.events] == ["verdict_ready"]


def test_claim_runner_output_occurrence_only_first_last_and_ambiguous(tmp_path: Path) -> None:
    from types import SimpleNamespace

    claims_file = _load_fixture_claims()
    base_claim = claims_file.claims[0]
    src_repo = _make_fake_repo(tmp_path / "src_occ")

    def _run_with_output(
        *,
        occurrence: str | None,
        stdout: str,
        stderr: str = "",
        reported_value: float = 0.864,
    ) -> Verdict:
        out_spec: Any = base_claim.entry.output
        if occurrence is not None:
            out_spec = SimpleNamespace(
                kind=base_claim.entry.output.kind,
                pattern=r"Test acc:\s*([0-9.]+)",
                occurrence=occurrence,
            )
        claim = base_claim.model_copy(
            update={
                "reported": reported_value,
                "reported_unit": "fraction",
                "reported_resolution": 0.001,
                "entry": base_claim.entry.model_copy(update={"output": out_spec})
                if occurrence is not None
                else base_claim.entry,
            }
        )
        runner = SandboxClaimRunner(
            repo=claims_file.repo,
            job_id=f"job-occ-{occurrence or 'default'}",
            runs_root=tmp_path / "runs",
            checkout_fn=_make_checkout_stub(src_repo),
            detect_env_fn=lambda _: _fake_install_plan(),
            sandbox_fn=lambda repo_dir, argv, **kw: _make_fake_sandbox_result(
                repo_dir=repo_dir, argv=argv, stdout=stdout, stderr=stderr, **kw
            ),
        )
        return runner.run(claim, _default_run_config())

    # Single match with ONLY / default -> MATCH_WITHIN_TOLERANCE
    v_single = _run_with_output(occurrence="only", stdout="Test acc: 0.864\n", reported_value=0.864)
    assert v_single.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE

    # Multiple matches with ONLY -> UNVERIFIABLE_NO_ARTIFACTS / METRIC_NOT_FOUND
    # (ambiguous match detail). Even if stderr also contains a single match,
    # stdout ambiguity must not be masked.
    v_ambig = _run_with_output(
        occurrence="only",
        stdout="Test acc: 0.500\nTest acc: 0.864\n",
        stderr="Test acc: 0.864\n",
        reported_value=0.864,
    )
    assert v_ambig.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert v_ambig.reason_code == ReasonCode.METRIC_NOT_FOUND
    assert v_ambig.traceback is not None and "ambiguous match" in v_ambig.traceback

    # FIRST selects 0.710; LAST selects 0.864
    v_first = _run_with_output(
        occurrence="first",
        stdout="Test acc: 0.710\nTest acc: 0.864\n",
        reported_value=0.710,
    )
    assert v_first.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert v_first.measured_agg == pytest.approx(0.710)

    v_last = _run_with_output(
        occurrence="last",
        stdout="Test acc: 0.710\nTest acc: 0.864\n",
        reported_value=0.864,
    )
    assert v_last.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert v_last.measured_agg == pytest.approx(0.864)

    # Missing match -> METRIC_NOT_FOUND
    v_missing = _run_with_output(occurrence="only", stdout="loss: 0.12\n")
    assert v_missing.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert v_missing.reason_code == ReasonCode.METRIC_NOT_FOUND

    # Invalid value with ONLY -> METRIC_NOT_FOUND
    v_invalid = _run_with_output(occurrence="bad_mode", stdout="Test acc: 0.864\n")
    assert v_invalid.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert v_invalid.reason_code == ReasonCode.METRIC_NOT_FOUND
