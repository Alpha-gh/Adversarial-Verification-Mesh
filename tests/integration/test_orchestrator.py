"""Integration tests for orchestrator settings, guard, state machine, budgets, and CLI."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mesh.cli import app
from mesh.contracts import (
    Claim,
    ClaimsFile,
    ReasonCode,
    RunConfig,
    Verdict,
    VerdictKind,
)
from mesh.orchestrator import (
    ApprovalRequiredError,
    BudgetExceededError,
    InvalidInputURLError,
    InvalidTransitionError,
    JobRecord,
    JobState,
    MeshSettings,
    Orchestrator,
    assert_transition,
    load_settings,
    read_trace_events,
    redact_secrets,
    validate_arxiv_url,
)
from mesh.orchestrator.stubs import FakeClaimExtractor, FakeClaimRunner

REPO_ROOT = Path(__file__).resolve().parents[2]
CLAIMS_FIXTURE = REPO_ROOT / "fixtures" / "claims.json"


class SpyExtractor:
    """Test extractor that records calls and returns a configurable ClaimsFile."""

    def __init__(self, claims_file: ClaimsFile | None = None) -> None:
        self.calls: list[str] = []
        self._claims_file = claims_file or FakeClaimExtractor().extract("")

    def extract(self, arxiv_url: str) -> ClaimsFile:
        self.calls.append(arxiv_url)
        return self._claims_file


class SlowRunner:
    """Test runner that tracks concurrency and optionally sleeps."""

    def __init__(self, sleep_s: float = 0.05) -> None:
        self._sleep_s = sleep_s
        self._lock = threading.Lock()
        self.active = 0
        self.peak_active = 0
        self.calls = 0
        self._delegate = FakeClaimRunner()

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict:
        with self._lock:
            self.active += 1
            self.calls += 1
            self.peak_active = max(self.peak_active, self.active)
        try:
            time.sleep(self._sleep_s)
            return self._delegate.run(claim, run_config)
        finally:
            with self._lock:
                self.active -= 1


def _settings_for(tmp_path: Path, **kwargs: object) -> MeshSettings:
    return MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db", **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://arxiv.org/abs/2401.01234", "https://arxiv.org/abs/2401.01234"),
        ("https://arxiv.org/abs/2401.01234v2", "https://arxiv.org/abs/2401.01234v2"),
        ("https://arxiv.org/pdf/2401.01234.pdf", "https://arxiv.org/pdf/2401.01234"),
        ("http://arxiv.org/pdf/2401.01234v1", "https://arxiv.org/pdf/2401.01234v1"),
        ("https://arxiv.org/abs/cs/0601001", "https://arxiv.org/abs/cs/0601001"),
    ],
)
def test_guard_accepts_public_arxiv_urls(raw: str, expected: str) -> None:
    assert validate_arxiv_url(raw) == expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "https://gitlab.com/org/repo",
        "https://github.com/org/repo",
        "/tmp/paper.pdf",
        "file:///etc/passwd",
        "https://arxiv.org/html/2401.01234v1",
        "https://arxiv.org/abs/2401.01234.pdf",
        "https://arxiv.org/abs/2401.01234?foo=bar",
        "https://user:pass@arxiv.org/abs/2401.01234",
        "https://arxiv.org/abs/../secret",
    ],
)
def test_guard_rejects_invalid_urls_before_extractor(tmp_path: Path, bad_url: str) -> None:
    spy = SpyExtractor()
    orch = Orchestrator(_settings_for(tmp_path), extractor=spy)

    with pytest.raises(InvalidInputURLError):
        orch.create_job(bad_url)

    assert spy.calls == []


def test_settings_toml_env_and_stage_registry_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin_file = tmp_path / "custom_stage_mod.py"
    plugin_file.write_text(
        """
from mesh.contracts import ClaimsFile
from mesh.orchestrator.stubs import FakeClaimExtractor


class SwappedExtractor:
    def extract(self, arxiv_url: str) -> ClaimsFile:
        del arxiv_url
        base = FakeClaimExtractor().extract("")
        return base.model_copy(
            update={"paper": base.paper.model_copy(update={"title": "Swapped Via Config"})}
        )
""",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    cfg = tmp_path / "mesh.toml"
    cfg.write_text(
        f"""
runs_dir = "{(tmp_path / "custom_runs").as_posix()}"

[stages]
extractor = "custom_stage_mod:SwappedExtractor"

[budgets]
max_claims = 2
max_llm_tokens = 5000
""",
        encoding="utf-8",
    )
    settings = load_settings(cfg, env={"MESH_MAX_CLAIMS": "5", "MESH_MAX_CONCURRENCY": "4"})

    assert settings.budgets.max_claims == 5
    assert settings.budgets.max_llm_tokens == 5000
    assert settings.worker.max_concurrency == 4
    assert settings.resolved_db_path == tmp_path / "custom_runs" / "mesh.db"

    orch = Orchestrator(settings)
    job = orch.create_job("https://arxiv.org/abs/2401.01234")
    claims = orch.extract_job(job.job_id)
    assert claims.paper.title == "Swapped Via Config"


def test_state_machine_rejects_illegal_transitions_and_redacts_secrets(tmp_path: Path) -> None:
    with pytest.raises(InvalidTransitionError):
        assert_transition(JobState.QUEUED, JobState.RUNNING)
    with pytest.raises(InvalidTransitionError):
        assert_transition(JobState.REPORTED, JobState.RUNNING)

    orch = Orchestrator(_settings_for(tmp_path))
    job = orch.create_job("https://arxiv.org/abs/2401.01234")
    with pytest.raises(InvalidTransitionError):
        orch.store.transition(job.job_id, JobState.JUDGED)

    redacted = redact_secrets("failed with key sk-abc123def456ghi789 and API_KEY=supersecret")
    assert "sk-abc123def456ghi789" not in redacted
    assert "supersecret" not in redacted

    events = read_trace_events(job.artifacts.trace_path)
    assert events[0]["from"] is None
    assert events[0]["to"] == "QUEUED"
    assert {"timestamp", "from", "to", "detail"} <= set(events[0].keys())


def test_approval_gate_blocks_unapproved_or_non_execute_run(tmp_path: Path) -> None:
    orch = Orchestrator(_settings_for(tmp_path))
    job = orch.create_job("https://arxiv.org/abs/2401.01234")
    orch.extract_job(job.job_id)

    assert orch.store.require_job(job.job_id).job_state == JobState.AWAITING_APPROVAL

    with pytest.raises(ApprovalRequiredError):
        orch.run_job(job.job_id, execute=False)

    with pytest.raises(ApprovalRequiredError):
        orch.run_job(job.job_id, execute=True)

    orch.approve_job(job.job_id, approved_by="test-user")
    with pytest.raises(ApprovalRequiredError):
        orch.run_job(job.job_id, execute=False)

    verdicts = orch.run_job(job.job_id, execute=True)
    assert len(verdicts.verdicts) == 2


def test_budgets_drop_claims_and_fail_on_tokens_or_wall_time(tmp_path: Path) -> None:
    base = ClaimsFile.model_validate_json(CLAIMS_FIXTURE.read_text(encoding="utf-8"))
    second_claim = base.claims[0].model_copy(update={"claim_id": "arxiv:2401.01234v2#tab2.r4.c2"})
    multi = base.model_copy(update={"claims": [base.claims[0], second_claim]})

    # max_claims drops extras and logs them.
    s_claims = _settings_for(tmp_path / "claims_cap", budgets={"max_claims": 1})
    orch_claims = Orchestrator(s_claims, extractor=SpyExtractor(multi))
    j_claims = orch_claims.create_job("https://arxiv.org/abs/2401.01234")
    extracted = orch_claims.extract_job(j_claims.job_id)
    assert len(extracted.claims) == 1
    assert orch_claims.store.require_job(j_claims.job_id).dropped_claims == 1
    events = read_trace_events(j_claims.artifacts.trace_path)
    assert any("dropped 1 claim(s)" in (e["detail"] or "") for e in events)

    # max_llm_tokens fails job with named reason.
    s_tokens = _settings_for(tmp_path / "token_cap", budgets={"max_llm_tokens": 10})
    orch_tokens = Orchestrator(s_tokens, extractor=SpyExtractor(base))
    j_tokens = orch_tokens.create_job("https://arxiv.org/abs/2401.01234")
    with pytest.raises(BudgetExceededError) as exc_tok:
        orch_tokens.extract_job(j_tokens.job_id)
    assert exc_tok.value.reason == "MAX_LLM_TOKENS_EXCEEDED"
    failed_tok = orch_tokens.store.require_job(j_tokens.job_id)
    assert failed_tok.job_state == JobState.FAILED
    assert failed_tok.failure_reason == "MAX_LLM_TOKENS_EXCEEDED"

    # max_wall_s fails job with named reason during Stage 2.
    s_wall = _settings_for(tmp_path / "wall_cap", budgets={"max_wall_s": 0.01})
    orch_wall = Orchestrator(
        s_wall,
        extractor=SpyExtractor(base),
        runner=SlowRunner(sleep_s=0.05),
    )
    j_wall = orch_wall.create_job("https://arxiv.org/abs/2401.01234")
    orch_wall.extract_job(j_wall.job_id)
    orch_wall.approve_job(j_wall.job_id, approved_by="test")
    with pytest.raises(BudgetExceededError) as exc_wall:
        orch_wall.run_job(j_wall.job_id, execute=True)
    assert exc_wall.value.reason == "MAX_WALL_TIME_EXCEEDED"
    failed_wall = orch_wall.store.require_job(j_wall.job_id)
    assert failed_wall.job_state == JobState.FAILED
    assert failed_wall.failure_reason == "MAX_WALL_TIME_EXCEEDED"


def test_resume_after_simulated_crash_skips_extraction(tmp_path: Path) -> None:
    spy = SpyExtractor()
    orch = Orchestrator(_settings_for(tmp_path), extractor=spy)

    job_dir = tmp_path / "crashjob001"
    job_dir.mkdir(parents=True)
    (job_dir / "runs").mkdir()
    (job_dir / "claims.json").write_text(
        CLAIMS_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8"
    )

    seeded = JobRecord(
        job_id="crashjob001",
        arxiv_url="https://arxiv.org/abs/2401.01234",
        arxiv_id="2401.01234",
        state=JobState.RUNNING.value,
        approved=True,
        approved_at="2026-12-19T12:00:00Z",
        approved_by="test",
        created_at="2026-12-19T12:00:00Z",
        updated_at="2026-12-19T12:00:00Z",
        artifact_dir=str(job_dir),
    )
    orch.store.save_seeded_job(seeded)

    final = orch.resume_job("crashjob001", execute=True)
    assert final.job_state == JobState.REPORTED
    assert spy.calls == []
    assert (job_dir / "verdicts.json").is_file()
    assert (job_dir / "report.md").is_file()
    assert (job_dir / "report.html").is_file()

    verdicts_payload = json.loads((job_dir / "verdicts.json").read_text(encoding="utf-8"))
    unverifiable = [
        v
        for v in verdicts_payload["verdicts"]
        if v["verdict"] == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    ]
    assert len(unverifiable) == 1
    assert unverifiable[0]["reason_code"] == ReasonCode.NO_REPO


def test_worker_loop_enforces_max_concurrency(tmp_path: Path) -> None:
    slow = SlowRunner(sleep_s=0.06)
    settings = _settings_for(tmp_path, worker={"max_concurrency": 2})
    orch = Orchestrator(settings, runner=slow)

    job_ids: list[str] = []
    for _ in range(5):
        job = orch.create_job("https://arxiv.org/abs/2401.01234")
        orch.extract_job(job.job_id)
        orch.approve_job(job.job_id, approved_by="test")
        job_ids.append(job.job_id)

    results = orch.run_batch(job_ids, execute=True)
    assert all(j.job_state == JobState.REPORTED for j in results)
    assert slow.calls == 5
    assert slow.peak_active <= 2


def test_cli_commands_end_to_end(tmp_path: Path) -> None:
    runner = CliRunner()

    assert runner.invoke(app, ["rerun"]).output.strip() == "not implemented yet"
    assert runner.invoke(app, ["eval"]).output.strip() == "not implemented yet"

    bad = runner.invoke(
        app, ["extract", "https://gitlab.com/org/repo", "--runs-dir", str(tmp_path)]
    )
    assert bad.exit_code != 0

    ext = runner.invoke(
        app, ["extract", "https://arxiv.org/abs/2401.01234", "--runs-dir", str(tmp_path)]
    )
    assert ext.exit_code == 0, ext.output
    job_id = ext.output.splitlines()[0].split(": ", 1)[1].strip()
    assert "AWAITING_APPROVAL" in ext.output
    assert "python eval.py --ckpt resnet20.pt" in ext.output

    blocked = runner.invoke(app, ["run", job_id, "--execute", "--runs-dir", str(tmp_path)])
    assert blocked.exit_code != 0

    ran = runner.invoke(app, ["run", job_id, "--approve", "--execute", "--runs-dir", str(tmp_path)])
    assert ran.exit_code == 0, ran.output
    assert "State: JUDGED" in ran.output

    rep = runner.invoke(app, ["report", job_id, "--runs-dir", str(tmp_path)])
    assert rep.exit_code == 0, rep.output
    assert "State: REPORTED" in rep.output
    assert (tmp_path / job_id / "report.md").is_file()
    assert (tmp_path / job_id / "report.html").is_file()
