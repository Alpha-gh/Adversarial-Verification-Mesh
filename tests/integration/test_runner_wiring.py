"""Contract and integration tests for Stage 2 runner wiring and typed event payloads."""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from mesh.cli import app
from mesh.contracts import (
    EVENT_PAYLOAD_MODELS,
    Claim,
    ClaimStartedPayload,
    PhaseStartedPayload,
    RepoRef,
    ResourceSamplePayload,
    RunConfig,
    Verdict,
    VerdictReadyPayload,
)
from mesh.orchestrator import (
    DEFAULT_RUNNER_SPEC,
    ERROR_CODE_RUNNER_NOT_CONFIGURED,
    REAL_RUNNER_SPEC,
    ConfigError,
    JobState,
    MeshSettings,
    Orchestrator,
    OverlayState,
    check_docker_available,
    load_settings,
    read_run_events,
    resolve_runner_spec,
)
from mesh.orchestrator.stubs import FakeClaimRunner

GOLDEN_EVENTS_PATH = Path(__file__).resolve().parent / "golden" / "events.json"
CLAIM_ID = "arxiv:2401.01234v2#tab2.r3.c2"


class RunnerNotConfiguredError(RuntimeError):
    """Test double matching Member B's RunnerNotConfiguredError class name."""


class RecordingConfigurableRunner:
    """Fake runner exposing configure_job(repo, job_id, runs_root)."""

    def __init__(self) -> None:
        self.call_order: list[str] = []
        self.configured_args: list[tuple[RepoRef | None, str, Path]] = []
        self._delegate = FakeClaimRunner()

    def configure_job(self, repo: RepoRef | None, job_id: str, runs_root: Path) -> None:
        self.call_order.append("configure_job")
        self.configured_args.append((repo, job_id, runs_root))

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict:
        self.call_order.append("run")
        return self._delegate.run(claim, run_config)


class UnconfiguredRaisingRunner:
    """Fake runner that always raises RunnerNotConfiguredError from run()."""

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict:
        del claim, run_config
        msg = "configure_job() was not called before run()"
        raise RunnerNotConfiguredError(msg)


def test_golden_event_fixtures_validate_against_payload_models() -> None:
    events = json.loads(GOLDEN_EVENTS_PATH.read_text(encoding="utf-8"))
    assert len(events) == 5

    for event in events:
        model = EVENT_PAYLOAD_MODELS[event["type"]]
        model.model_validate(event["payload"])

    # Verify exact phase pair coverage.
    phases = [e["payload"] for e in events if e["type"] == "phase_started"]
    assert phases == [
        {"phase": "A_install", "network": "allowlist"},
        {"phase": "B_run", "network": "none"},
    ]


def test_invalid_event_payloads_are_rejected() -> None:
    with pytest.raises(ValidationError):
        PhaseStartedPayload.model_validate({"phase": "phase_b", "network": "none"})
    with pytest.raises(ValidationError):
        PhaseStartedPayload.model_validate({"phase": "A_install", "network": "public"})
    with pytest.raises(ValidationError):
        PhaseStartedPayload.model_validate({"phase": "B_run", "network": "none", "extra": "nope"})
    with pytest.raises(ValidationError):
        ClaimStartedPayload.model_validate({"argv": ["python"], "shell": True})
    with pytest.raises(ValidationError):
        ResourceSamplePayload.model_validate(
            {"cpu_pct": -1.0, "mem_mb": 100.0, "elapsed_s": 1.0, "timeout_s": 60.0}
        )
    with pytest.raises(ValidationError):
        ResourceSamplePayload.model_validate(
            {"cpu_pct": 10.0, "mem_mb": 100.0, "elapsed_s": 1.0}  # missing timeout_s
        )
    with pytest.raises(ValidationError):
        VerdictReadyPayload.model_validate({"verdict": "MISMATCH", "reason_code": "IN_BAND"})


def test_stub_runner_emitted_events_validate_against_payload_models(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings)
    job = orch.create_job("https://arxiv.org/abs/2401.01234v2")
    orch.extract_job(job.job_id)
    orch.approve_job(job.job_id, approved_by="test")
    orch.run_job(job.job_id, execute=True)

    events = read_run_events(job.artifacts.events_path)
    assert len(events) == 5
    for event in events:
        model = EVENT_PAYLOAD_MODELS[event["type"]]
        model.model_validate(event["payload"])

    phases = [e["payload"] for e in events if e["type"] == "phase_started"]
    assert phases == [
        {"phase": "A_install", "network": "allowlist"},
        {"phase": "B_run", "network": "none"},
    ]
    sample = next(e["payload"] for e in events if e["type"] == "resource_sample")
    assert set(sample.keys()) == {"cpu_pct", "mem_mb", "elapsed_s", "timeout_s"}


def test_configure_job_called_on_both_normal_and_overlay_paths(tmp_path: Path) -> None:
    runner = RecordingConfigurableRunner()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, runner=runner)

    job = orch.create_job("https://arxiv.org/abs/2401.01234v2")
    claims = orch.extract_job(job.job_id)
    orch.approve_job(job.job_id, approved_by="test")
    orch.run_job(job.job_id, execute=True)
    orch.report_job(job.job_id)

    assert runner.call_order == ["configure_job", "run"]
    assert runner.configured_args[0] == (claims.repo, job.job_id, tmp_path)

    # Overlay rerun path must also call configure_job before run().
    ovl = orch.submit_overlay(
        job.job_id,
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--device", "cpu"]\n',
        actor="author",
    )
    approved, verdict = orch.approve_overlay(ovl.overlay_id, actor="maintainer")
    assert approved.overlay_state == OverlayState.RERUN_DONE
    assert verdict is not None
    assert runner.call_order == ["configure_job", "run", "configure_job", "run"]
    assert runner.configured_args[1] == (claims.repo, job.job_id, tmp_path)


def test_runner_not_configured_error_fails_job_not_skipped(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, runner=UnconfiguredRaisingRunner())

    job = orch.create_job("https://arxiv.org/abs/2401.01234v2")
    orch.extract_job(job.job_id)
    orch.approve_job(job.job_id, approved_by="test")

    with pytest.raises(RunnerNotConfiguredError):
        orch.run_job(job.job_id, execute=True)

    failed = orch.store.require_job(job.job_id)
    assert failed.job_state == JobState.FAILED
    assert failed.failure_reason == ERROR_CODE_RUNNER_NOT_CONFIGURED
    assert not job.artifacts.verdicts_path.exists()

    events = read_run_events(job.artifacts.events_path)
    assert len(events) == 1
    assert events[0]["type"] == "job_failed"
    assert events[0]["payload"]["error_code"] == ERROR_CODE_RUNNER_NOT_CONFIGURED


def test_runner_not_configured_error_on_overlay_path(tmp_path: Path) -> None:
    good_orch = Orchestrator(
        MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db"),
        runner=RecordingConfigurableRunner(),
    )
    job = good_orch.create_job("https://arxiv.org/abs/2401.01234v2")
    good_orch.extract_job(job.job_id)
    good_orch.approve_job(job.job_id, approved_by="test")
    good_orch.run_job(job.job_id, execute=True)
    good_orch.report_job(job.job_id)

    ovl = good_orch.submit_overlay(
        job.job_id,
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--device", "cpu"]\n',
        actor="author",
    )

    bad_orch = Orchestrator(
        MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db"),
        runner=UnconfiguredRaisingRunner(),
    )
    with pytest.raises(RunnerNotConfiguredError):
        bad_orch.approve_overlay(ovl.overlay_id, actor="maintainer")

    failed_ovl = bad_orch.store.require_overlay(ovl.overlay_id)
    assert failed_ovl.overlay_state == OverlayState.RERUN_FAILED
    assert failed_ovl.verdict_path is None

    events = read_run_events(job.artifacts.events_path)
    assert events[-1]["type"] == "job_failed"
    assert events[-1]["payload"]["error_code"] == ERROR_CODE_RUNNER_NOT_CONFIGURED


def test_runner_selection_and_docker_unavailable_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Default stays stub.
    assert load_settings(env={}).stages.runner == DEFAULT_RUNNER_SPEC
    assert resolve_runner_spec("stub") == DEFAULT_RUNNER_SPEC
    assert resolve_runner_spec("sandbox") == REAL_RUNNER_SPEC
    assert resolve_runner_spec("real") == REAL_RUNNER_SPEC
    assert load_settings(env={"MESH_RUNNER": "sandbox"}).stages.runner == REAL_RUNNER_SPEC

    class _FakeDockerError(RuntimeError):
        pass

    def _fail_from_env() -> Any:
        msg = "connection refused"
        raise _FakeDockerError(msg)

    fake_docker = types.SimpleNamespace(from_env=_fail_from_env)
    monkeypatch.setitem(__import__("sys").modules, "docker", fake_docker)

    with pytest.raises(ConfigError) as exc_info:
        check_docker_available()
    assert "Docker is unavailable" in str(exc_info.value)

    cli_runner = CliRunner()
    res = cli_runner.invoke(
        app,
        [
            "all",
            "https://arxiv.org/abs/2401.01234",
            "--runner",
            "sandbox",
            "--execute",
            "--runs-dir",
            str(tmp_path),
        ],
    )
    assert res.exit_code != 0
    assert "Docker is unavailable" in res.output
