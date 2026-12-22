"""Integration tests for author overlay submit, approve, reject, and rerun workflow."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from mesh.api import create_app
from mesh.cli import app
from mesh.contracts import Claim, ClaimsFile, ReasonCode, RunConfig, Verdict, VerdictKind
from mesh.contracts.export_schema import DEFAULT_SCHEMA_DIR
from mesh.orchestrator import (
    MeshSettings,
    Orchestrator,
    OverlayState,
    OverlayValidationError,
    parse_overlay_yaml,
    read_status_events,
)
from mesh.orchestrator.stubs import FakeClaimExtractor, FakeClaimRunner
from mesh.reporter import find_banned_words, lint_reporter_assets

REPO_ROOT = Path(__file__).resolve().parents[2]
VALID_PDF = REPO_ROOT / "fixtures" / "sample_arxiv_paper.pdf"
CLAIM_ID = "arxiv:2401.01234v2#tab2.r3.c2"


class SpyExtractor:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def extract(self, arxiv_url: str) -> ClaimsFile:
        self.calls.append(arxiv_url)
        return FakeClaimExtractor().extract(arxiv_url)


class SpyRunner:
    def __init__(self) -> None:
        self.calls: list[Claim] = []
        self._delegate = FakeClaimRunner()

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict:
        self.calls.append(claim)
        base = self._delegate.run(claim, run_config)
        if "--device" in claim.entry.argv:
            return base.model_copy(
                update={
                    "verdict": VerdictKind.MATCH_WITHIN_TOLERANCE,
                    "reason_code": ReasonCode.IN_BAND,
                    "measured_runs": [0.911],
                    "measured_agg": 0.911,
                    "delta": -0.001,
                    "commands_run": [*base.commands_run, claim.entry.argv],
                }
            )
        return base


def _seed_reported_url_job(
    tmp_path: Path,
    *,
    extractor: SpyExtractor | None = None,
    runner: SpyRunner | None = None,
) -> tuple[Orchestrator, str, SpyExtractor, SpyRunner]:
    spy_ext = extractor or SpyExtractor()
    spy_run = runner or SpyRunner()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=spy_ext, runner=spy_run)
    job = orch.create_job("https://arxiv.org/abs/2401.01234v2")
    orch.extract_job(job.job_id)
    orch.approve_job(job.job_id, approved_by="test")
    orch.run_job(job.job_id, execute=True)
    orch.report_job(job.job_id)
    return orch, job.job_id, spy_ext, spy_run


def test_accepts_safe_flags_and_rejects_hostile_overlays() -> None:
    good = parse_overlay_yaml(
        f"""
claim_id: "{CLAIM_ID}"
extra_flags:
  - "--device"
  - "cpu"
  - "--batch-size=32"
dependency_pins:
  - "torch==2.3.1"
env:
  CUBLAS_WORKSPACE_CONFIG: ":4096:8"
note: "CPU fallback"
"""
    )
    assert good.extra_flags == ["--device", "cpu", "--batch-size=32"]
    assert good.dependency_pins == ["torch==2.3.1"]

    bad_payloads = [
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["; curl x"]',
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--a && rm -rf /"]',
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["$(id)"]',
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["/etc/passwd"]',
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["../secret.py"]',
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--cfg=../secret.yaml"]',
        f'claim_id: "{CLAIM_ID}"\ndockerfile_patch: "FROM python:3.11"',
        f'claim_id: "{CLAIM_ID}"\ndockerfile: "RUN whoami"',
        f'claim_id: "{CLAIM_ID}"\nunknown_key: true',
        f'claim_id: "{CLAIM_ID}"\ndependency_pins: ["torch>=2.0"]',
        f'claim_id: "{CLAIM_ID}"\ndependency_pins: ["git+https://evil.example/pkg.git"]',
    ]
    for raw in bad_payloads:
        with pytest.raises(OverlayValidationError):
            parse_overlay_yaml(raw)


def test_overlay_lifecycle_append_only_log_and_history_report(tmp_path: Path) -> None:
    orch, job_id, _, spy_run = _seed_reported_url_job(tmp_path)
    job = orch.store.require_job(job_id)
    orig_verdicts_bytes = job.artifacts.verdicts_path.read_bytes()
    initial_runner_calls = len(spy_run.calls)

    raw_overlay = f"""
claim_id: "{CLAIM_ID}"
extra_flags:
  - "--device"
  - "cpu"
dependency_pins:
  - "torch==2.3.1"
env:
  CUBLAS_WORKSPACE_CONFIG: ":4096:8"
  MY_API_KEY: "should-be-redacted"
"""
    ovl = orch.submit_overlay(job_id, raw_overlay, actor="author-1")
    assert ovl.overlay_state == OverlayState.AWAITING_APPROVAL
    # Nothing runs before explicit approval.
    assert len(spy_run.calls) == initial_runner_calls

    log_after_submit = job.artifacts.status_log_path.read_bytes()
    assert len(read_status_events(job.artifacts.status_log_path)) == 2

    approved, new_verdict = orch.approve_overlay(ovl.overlay_id, actor="maintainer-1")
    assert approved.overlay_state == OverlayState.RERUN_DONE
    assert new_verdict is not None
    assert new_verdict.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert len(spy_run.calls) == initial_runner_calls + 1
    assert spy_run.calls[-1].entry.argv[-2:] == ["--device", "cpu"]

    # Earlier lines of status_log.jsonl must remain byte-identical.
    log_after_approve = job.artifacts.status_log_path.read_bytes()
    assert log_after_approve.startswith(log_after_submit)
    assert len(log_after_approve) > len(log_after_submit)

    events = read_status_events(job.artifacts.status_log_path)
    assert len(events) == 4
    assert events[-1]["event"] == "RERUN_DONE"
    assert events[-1]["original_verdict_ref"] == f"verdicts.json#{CLAIM_ID}"
    assert events[-1]["new_verdict_ref"] == f"overlays/{ovl.overlay_id}/verdict.json#{CLAIM_ID}"
    assert events[-1]["recorded_pins"] == ["torch==2.3.1"]
    assert events[-1]["recorded_env"]["MY_API_KEY"] == "[REDACTED]"
    assert "should-be-redacted" not in log_after_approve.decode("utf-8")

    # Original verdicts.json is completely unchanged.
    assert job.artifacts.verdicts_path.read_bytes() == orig_verdicts_bytes

    # Separate overlay verdict file validates against verdict.schema.json.
    assert approved.verdict_path is not None
    verdict_schema = json.loads(
        (DEFAULT_SCHEMA_DIR / "verdict.schema.json").read_text(encoding="utf-8")
    )
    ov_verdict_payload = json.loads(Path(approved.verdict_path).read_text(encoding="utf-8"))
    jsonschema.validate(instance=ov_verdict_payload, schema=verdict_schema)

    # Report includes History section with side-by-side comparison and limitation note.
    report_md = job.artifacts.report_md_path.read_text(encoding="utf-8")
    assert "## History" in report_md
    assert "ORIGINAL" in report_md
    assert ovl.overlay_id in report_md
    assert "--device cpu" in report_md
    assert "frozen v0.1 contract" in report_md
    assert find_banned_words(report_md) == []
    assert lint_reporter_assets() == []


def test_rejected_overlay_never_calls_runner(tmp_path: Path) -> None:
    orch, job_id, _, spy_run = _seed_reported_url_job(tmp_path)
    calls_before = len(spy_run.calls)

    ovl = orch.submit_overlay(
        job_id,
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--device", "cpu"]\n',
        actor="author",
    )
    rejected = orch.reject_overlay(ovl.overlay_id, actor="maintainer", reason="not needed")
    assert rejected.overlay_state == OverlayState.REJECTED
    assert len(spy_run.calls) == calls_before


def test_pdf_started_job_overlay_preserves_upload_and_records_pdf_sha(tmp_path: Path) -> None:
    spy_ext = SpyExtractor()
    spy_run = SpyRunner()
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=spy_ext, runner=spy_run)

    job, intake = orch.create_job_from_pdf(VALID_PDF)
    orch.extract_job(job.job_id)
    orch.approve_job(job.job_id, approved_by="test")
    orch.run_job(job.job_id, execute=True)
    orch.report_job(job.job_id)

    stored_pdf = job.artifacts.input_dir / VALID_PDF.name
    pdf_bytes_before = stored_pdf.read_bytes()
    verdicts_bytes_before = job.artifacts.verdicts_path.read_bytes()
    ext_calls_before = len(spy_ext.calls)
    expected_sha = hashlib.sha256(VALID_PDF.read_bytes()).hexdigest()
    assert intake.sha256 == expected_sha

    ovl = orch.submit_overlay(
        job.job_id,
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--device", "cpu"]\n',
        actor="author-pdf",
    )
    approved, _ = orch.approve_overlay(ovl.overlay_id, actor="maintainer-pdf")
    assert approved.overlay_state == OverlayState.RERUN_DONE

    # Extractor is never called again; PDF and verdicts.json stay byte-identical.
    assert len(spy_ext.calls) == ext_calls_before
    assert stored_pdf.read_bytes() == pdf_bytes_before
    assert job.artifacts.verdicts_path.read_bytes() == verdicts_bytes_before

    events = read_status_events(job.artifacts.status_log_path)
    assert all(e["input_source"] == f"pdf:sha256:{expected_sha}" for e in events)
    assert all(str(VALID_PDF) not in json.dumps(e) for e in events)

    # Rejected overlay on PDF job never touches runner.
    runner_calls_before = len(spy_run.calls)
    ovl2 = orch.submit_overlay(
        job.job_id,
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--seed", "7"]\n',
        actor="author-pdf",
    )
    orch.reject_overlay(ovl2.overlay_id, actor="maintainer-pdf", reason="skip")
    assert len(spy_run.calls) == runner_calls_before


def test_cli_overlay_workflow(tmp_path: Path) -> None:
    runner = CliRunner()
    all_res = runner.invoke(
        app, ["all", "https://arxiv.org/abs/2401.01234", "--execute", "--runs-dir", str(tmp_path)]
    )
    assert all_res.exit_code == 0, all_res.output
    job_id = Path(all_res.output.strip()).name

    overlay_file = tmp_path / "overlay.yaml"
    overlay_file.write_text(
        f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--device", "cpu"]\n',
        encoding="utf-8",
    )

    sub = runner.invoke(
        app,
        [
            "rerun",
            "--overlay",
            str(overlay_file),
            "--job",
            job_id,
            "--actor",
            "cli-author",
            "--runs-dir",
            str(tmp_path),
        ],
    )
    assert sub.exit_code == 0, sub.output
    ovl_id = sub.output.splitlines()[0].split(": ", 1)[1].strip()
    assert "AWAITING_APPROVAL" in sub.output

    app_res = runner.invoke(
        app,
        ["approve", ovl_id, "--actor", "cli-maint", "--runs-dir", str(tmp_path)],
    )
    assert app_res.exit_code == 0, app_res.output
    assert "RERUN_DONE" in app_res.output

    sub2 = runner.invoke(
        app,
        ["rerun", "--overlay", str(overlay_file), "--job", job_id, "--runs-dir", str(tmp_path)],
    )
    assert sub2.exit_code == 0, sub2.output
    ovl_id_2 = sub2.output.splitlines()[0].split(": ", 1)[1].strip()

    rej = runner.invoke(
        app,
        ["reject", ovl_id_2, "--reason", "duplicate", "--runs-dir", str(tmp_path)],
    )
    assert rej.exit_code == 0, rej.output
    assert "REJECTED" in rej.output


def test_api_overlay_endpoints_yaml_only(tmp_path: Path) -> None:
    orch, job_id, _, spy_run = _seed_reported_url_job(tmp_path)
    app_instance = create_app(orch.settings, orchestrator=orch)
    client = TestClient(app_instance)

    raw_yaml = f'claim_id: "{CLAIM_ID}"\nextra_flags: ["--device", "cpu"]\n'

    # Reject multipart file uploads and JSON content types with 415.
    multipart_resp = client.post(
        f"/api/jobs/{job_id}/overlays",
        files={"file": ("overlay.yaml", raw_yaml.encode("utf-8"), "application/yaml")},
    )
    assert multipart_resp.status_code == 415

    json_resp = client.post(
        f"/api/jobs/{job_id}/overlays",
        json={"claim_id": CLAIM_ID, "extra_flags": ["--device", "cpu"]},
    )
    assert json_resp.status_code == 415

    # Accept YAML body.
    created = client.post(
        f"/api/jobs/{job_id}/overlays",
        content=raw_yaml.encode("utf-8"),
        headers={"Content-Type": "application/yaml"},
    )
    assert created.status_code == 201, created.text
    ovl_id = created.json()["overlay_id"]
    assert created.json()["state"] == "AWAITING_APPROVAL"

    # Reject multipart on approve/reject endpoints too.
    assert (
        client.post(
            f"/api/overlays/{ovl_id}/approve",
            files={"file": ("a.yaml", b"actor: x\n", "application/yaml")},
        ).status_code
        == 415
    )

    approved = client.post(
        f"/api/overlays/{ovl_id}/approve",
        content=b"actor: api-maint\n",
        headers={"Content-Type": "text/yaml"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "RERUN_DONE"

    # Submit a second overlay and reject it.
    created2 = client.post(
        f"/api/jobs/{job_id}/overlays",
        content=raw_yaml.encode("utf-8"),
        headers={"Content-Type": "application/x-yaml"},
    )
    assert created2.status_code == 201
    ovl_id_2 = created2.json()["overlay_id"]
    calls_before = len(spy_run.calls)

    rejected = client.post(
        f"/api/overlays/{ovl_id_2}/reject",
        content=b"actor: api-maint\nreason: no longer needed\n",
        headers={"Content-Type": "application/yaml"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["state"] == "REJECTED"
    assert len(spy_run.calls) == calls_before

    listed = client.get(f"/api/jobs/{job_id}/overlays")
    assert listed.status_code == 200
    assert len(listed.json()["overlays"]) == 2
    assert len(listed.json()["status_log"]) >= 6
