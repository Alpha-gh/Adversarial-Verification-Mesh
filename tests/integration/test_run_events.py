"""Integration tests for per-job run events sink, injection, API, and CLI."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from mesh.api import create_app
from mesh.cli import app
from mesh.contracts import ClaimRunner
from mesh.orchestrator import (
    KNOWN_EVENT_TYPES,
    JsonlRunEventSink,
    MeshSettings,
    Orchestrator,
    RunEventSink,
    StageRegistry,
    load_stage,
    read_run_events,
)


def test_sink_conforms_to_protocol_and_writes_valid_events(tmp_path: Path) -> None:
    events_path = tmp_path / "events.jsonl"
    sink = JsonlRunEventSink(events_path)
    assert isinstance(sink, RunEventSink)

    sink.emit(
        {
            "seq": 1,
            "ts": "2026-12-19T12:00:00Z",
            "type": "custom_progress",
            "claim_id": "arxiv:2401.01234v2#tab2.r3.c2",
            "payload": {"step": "warmup", "pct": 50},
        }
    )

    events = read_run_events(events_path)
    assert len(events) == 1
    assert events[0]["type"] == "custom_progress"
    assert events[0]["payload"] == {"step": "warmup", "pct": 50}


def test_sink_handles_malformed_events_without_raising(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    events_path = tmp_path / "events.jsonl"
    sink = JsonlRunEventSink(events_path)

    with caplog.at_level(logging.WARNING):
        sink.emit("not-a-dict")
        sink.emit({"seq": 1})  # missing keys
        sink.emit({"seq": True, "ts": "t", "type": "x", "claim_id": None, "payload": {}})
        sink.emit({"seq": -1, "ts": "t", "type": "x", "claim_id": None, "payload": {}})
        sink.emit({"seq": 2, "ts": "t", "type": "", "claim_id": None, "payload": {}})
        sink.emit(
            {
                "seq": 3,
                "ts": "2026-12-19T12:00:03Z",
                "type": "phase_started",
                "claim_id": None,
                "payload": {"ok": True},
            }
        )

    assert len(caplog.records) >= 5
    events = read_run_events(events_path)
    assert len(events) == 1
    assert events[0]["seq"] == 3


def test_sink_truncates_oversized_payload_and_redacts_secrets(tmp_path: Path) -> None:
    events_path = tmp_path / "events.jsonl"
    sink = JsonlRunEventSink(events_path, max_payload_bytes=300)

    sink.emit(
        {
            "seq": 1,
            "ts": "2026-12-19T12:00:00Z",
            "type": "resource_sample",
            "claim_id": "c1",
            "payload": {
                "api_key": "super-secret-value",
                "note": "leaked sk-abc123def456ghi789",
            },
        }
    )
    sink.emit(
        {
            "seq": 2,
            "ts": "2026-12-19T12:00:01Z",
            "type": "resource_sample",
            "claim_id": "c1",
            "payload": {"blob": "x" * 2000},
        }
    )

    raw_text = events_path.read_text(encoding="utf-8")
    assert "super-secret-value" not in raw_text
    assert "sk-abc123def456ghi789" not in raw_text

    events = read_run_events(events_path)
    assert events[0]["payload"]["api_key"] == "[REDACTED]"
    assert "[REDACTED]" in events[0]["payload"]["note"]
    assert events[1]["payload"]["truncated"] is True
    assert events[1]["payload"]["original_bytes"] > 2000


def test_runner_without_event_sink_still_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = tmp_path / "legacy_runner_mod.py"
    plugin.write_text(
        """
from mesh.contracts import Claim, RunConfig, Verdict
from mesh.orchestrator.stubs import FakeClaimRunner


class LegacyNoSinkRunner:
    def __init__(self) -> None:
        self._delegate = FakeClaimRunner()

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict:
        return self._delegate.run(claim, run_config)
""",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    sink = JsonlRunEventSink(tmp_path / "events.jsonl")
    loaded = load_stage("legacy_runner_mod:LegacyNoSinkRunner", ClaimRunner, event_sink=sink)  # type: ignore[type-abstract]
    assert loaded.__class__.__name__ == "LegacyNoSinkRunner"

    settings = MeshSettings(
        runs_dir=tmp_path / "runs",
        db_path=tmp_path / "runs" / "mesh.db",
        stages=StageRegistry(runner="legacy_runner_mod:LegacyNoSinkRunner"),
    )
    orch = Orchestrator(settings)
    job = orch.create_job("https://arxiv.org/abs/2401.01234v2")
    orch.extract_job(job.job_id)
    orch.approve_job(job.job_id, approved_by="test")
    verdicts = orch.run_job(job.job_id, execute=True)
    assert len(verdicts.verdicts) == 2


def test_stub_job_writes_events_and_api_filters_since_seq(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings)
    job = orch.create_job("https://arxiv.org/abs/2401.01234v2")
    orch.extract_job(job.job_id)
    orch.approve_job(job.job_id, approved_by="test")
    orch.run_job(job.job_id, execute=True)

    assert job.artifacts.events_path.is_file()
    events = read_run_events(job.artifacts.events_path)
    event_types = [e["type"] for e in events]
    assert event_types == [
        "phase_started",
        "phase_started",
        "claim_started",
        "resource_sample",
        "verdict_ready",
    ]
    assert set(event_types) <= KNOWN_EVENT_TYPES
    assert [e["seq"] for e in events] == [1, 2, 3, 4, 5]
    assert all({"seq", "ts", "type", "claim_id", "payload"} <= set(e.keys()) for e in events)

    client = TestClient(create_app(settings, orchestrator=orch))
    all_resp = client.get(f"/api/jobs/{job.job_id}/events")
    assert all_resp.status_code == 200
    assert len(all_resp.json()["events"]) == 5

    filtered = client.get(f"/api/jobs/{job.job_id}/events?since_seq=3")
    assert filtered.status_code == 200
    assert [e["seq"] for e in filtered.json()["events"]] == [4, 5]

    missing = client.get("/api/jobs/missing-id/events")
    assert missing.status_code == 404
    assert missing.json()["code"] == "JOB_NOT_FOUND"


def test_cli_mesh_events_prints_and_filters(tmp_path: Path) -> None:
    runner = CliRunner()
    run_res = runner.invoke(
        app,
        ["all", "https://arxiv.org/abs/2401.01234", "--execute", "--runs-dir", str(tmp_path)],
    )
    assert run_res.exit_code == 0, run_res.output
    job_id = Path(run_res.output.strip()).name

    ev_res = runner.invoke(app, ["events", job_id, "--runs-dir", str(tmp_path)])
    assert ev_res.exit_code == 0, ev_res.output
    for event_type in ("phase_started", "claim_started", "resource_sample", "verdict_ready"):
        assert event_type in ev_res.output

    filt_res = runner.invoke(
        app, ["events", job_id, "--since-seq", "4", "--runs-dir", str(tmp_path)]
    )
    assert filt_res.exit_code == 0, filt_res.output
    assert "verdict_ready" in filt_res.output
    assert "phase_started" not in filt_res.output

    raw_lines = (tmp_path / job_id / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) == 5
    assert all(isinstance(json.loads(line), dict) for line in raw_lines)
