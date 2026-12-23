"""Offline integration tests for web approve -> background run -> report flow and Replies."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from mesh.api import create_app
from mesh.contracts import (
    ClaimsFile,
    EnvSnapshot,
    ReasonCode,
    RunConfig,
    Verdict,
    VerdictKind,
)
from mesh.orchestrator import (
    JobRecord,
    JobRunLock,
    JobState,
    MeshSettings,
    Orchestrator,
)
from mesh.orchestrator.states import utc_now_iso

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"


class _TwoClaimFakeExtractor:
    def extract(self, arxiv_url: str) -> ClaimsFile:
        raw = json.loads((FIXTURES_DIR / "claims.json").read_text(encoding="utf-8"))
        c1 = raw["claims"][0]
        c2 = json.loads(json.dumps(c1))
        c2["claim_id"] = "arxiv:2401.01234v2#tab2.r4.c2"
        c2["paper_ref"]["row_label"] = "ResNet-56"
        raw["claims"] = [c1, c2]
        return ClaimsFile.model_validate(raw)


def _make_verdict(claim_id: str, reported: float) -> Verdict:
    return Verdict(
        schema_version="1.0",
        claim_id=claim_id,
        verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
        reason_code=ReasonCode.IN_BAND,
        reported=reported,
        measured_runs=[reported],
        measured_agg=reported,
        delta=0.0,
        tolerance_applied=None,
        commands_run=[["python", "eval.py"]],
        runs=[],
        env=EnvSnapshot(image_digest="none", python="3.11", packages={}, commit="a" * 40),
        seed=42,
        traceback=None,
        judge_version="0.1.0",
    )


def test_approve_runs_only_selected_claims_records_stub_and_generates_report(
    tmp_path: Path,
) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings, extractor=_TwoClaimFakeExtractor())
    app = create_app(settings, orchestrator=orch)

    with TestClient(app) as client:
        cfg = client.get("/api/config")
        assert cfg.status_code == 200
        assert cfg.json()["runner_kind"] == "stub"
        assert cfg.json()["runner_available"] is True

        created = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"})
        assert created.status_code == 201
        job_id = created.json()["job_id"]
        assert created.json()["runner_kind"] == "unknown"

        claims = client.get(f"/api/jobs/{job_id}/claims").json()["claims"]
        assert len(claims) == 2
        first_id = claims[0]["claim_id"]

        # Unknown claim ID rejected before approval or run.
        bad_sel = client.post(
            f"/api/jobs/{job_id}/approve",
            json={"selected_claim_ids": [first_id, "does-not-exist"]},
        )
        assert bad_sel.status_code == 400
        assert bad_sel.json()["code"] == "INVALID_CLAIM_ID"
        assert orch.store.require_job(job_id).approved is False

        # Approve only the first claim -> background worker runs it and generates report.
        approved = client.post(
            f"/api/jobs/{job_id}/approve",
            json={"selected_claim_ids": [first_id], "approved_by": "reviewer"},
        )
        assert approved.status_code == 200, approved.text
        assert app.state.job_queue.wait_idle(timeout_s=5.0)

        status = client.get(f"/api/jobs/{job_id}").json()
        assert status["state"] == JobState.REPORTED.value
        assert status["runner_kind"] == "stub"

        # Verdicts include ONLY selected claim + skipped item(s).
        verdicts_body = client.get(f"/api/jobs/{job_id}/verdicts").json()
        assert verdicts_body["runner_kind"] == "stub"
        verdict_ids = [v["claim_id"] for v in verdicts_body["verdicts"]]
        assert first_id in verdict_ids
        assert claims[1]["claim_id"] not in verdict_ids

        # Report generated for JUDGED job.
        rep = client.get(f"/api/jobs/{job_id}/report?format=md")
        assert rep.status_code == 200
        assert len(rep.text.strip()) > 0

        # Duplicate approve rejected.
        dup = client.post(
            f"/api/jobs/{job_id}/approve",
            json={"selected_claim_ids": [first_id]},
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == "BAD_STATE"


def test_cli_run_without_selection_runs_all_claims(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    ran_ids: list[str] = []

    class _RecordingRunner:
        def run(self, claim: Any, _cfg: RunConfig) -> Verdict:
            ran_ids.append(claim.claim_id)
            return _make_verdict(claim.claim_id, claim.reported)

    orch = Orchestrator(settings, extractor=_TwoClaimFakeExtractor(), runner=_RecordingRunner())
    job = orch.create_job("https://arxiv.org/abs/2401.01234")
    orch.extract_job(job.job_id)
    orch.approve_job(job.job_id, approved_by="cli")  # selected_claim_ids=None
    vf = orch.run_job(job.job_id, execute=True)

    assert len(ran_ids) == 2
    assert len([v for v in vf.verdicts if v.verdict != VerdictKind.UNVERIFIABLE_NO_ARTIFACTS]) == 2


def test_single_worker_serializes_concurrent_approvals_and_handles_cancel(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    active = 0
    max_active = 0
    lock = threading.Lock()
    entered_first = threading.Event()
    release_first = threading.Event()
    cancelled_seen = False

    class _SlowRunner:
        def run(self, claim: Any, _cfg: RunConfig) -> Verdict:
            nonlocal active, max_active, cancelled_seen
            with lock:
                active += 1
                max_active = max(max_active, active)
            try:
                if not entered_first.is_set():
                    entered_first.set()
                    release_first.wait(timeout=2.0)
                else:
                    time.sleep(0.05)
                return _make_verdict(claim.claim_id, claim.reported)
            finally:
                with lock:
                    active -= 1

    orch = Orchestrator(settings, extractor=_TwoClaimFakeExtractor(), runner=_SlowRunner())
    app = create_app(settings, orchestrator=orch)

    with TestClient(app) as client:
        j1 = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"}).json()[
            "job_id"
        ]
        j2 = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"}).json()[
            "job_id"
        ]
        c_ids = [c["claim_id"] for c in client.get(f"/api/jobs/{j1}/claims").json()["claims"]]

        client.post(f"/api/jobs/{j1}/approve", json={"selected_claim_ids": c_ids})
        assert entered_first.wait(timeout=2.0)
        # While j1 is running, cancel j1 and enqueue j2.
        cancel_resp = client.post(f"/api/jobs/{j1}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["state"] == JobState.CANCELLED.value

        client.post(f"/api/jobs/{j2}/approve", json={"selected_claim_ids": c_ids[:1]})
        release_first.set()
        assert app.state.job_queue.wait_idle(timeout_s=5.0)

        assert max_active == 1
        # j1 stayed CANCELLED and got NO report.
        j1_status = client.get(f"/api/jobs/{j1}").json()
        assert j1_status["state"] == JobState.CANCELLED.value
        assert client.get(f"/api/jobs/{j1}/report?format=md").status_code == 409
        # j2 completed normally.
        assert client.get(f"/api/jobs/{j2}").json()["state"] == JobState.REPORTED.value
        assert not cancelled_seen


def test_startup_recovery_only_fails_unlocked_api_owned_jobs(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings)
    now = utc_now_iso()

    def _seed(job_id: str, owner: str | None) -> JobRecord:
        art = tmp_path / job_id
        rec = JobRecord(
            job_id=job_id,
            arxiv_url="https://arxiv.org/abs/2401.01234",
            arxiv_id="2401.01234",
            state=JobState.RUNNING.value,
            approved=True,
            created_at=now,
            updated_at=now,
            artifact_dir=str(art.resolve()),
            runner_owner=owner,
        )
        return orch.store.save_seeded_job(rec)

    dead_api = _seed("dead-api", "api:999999")
    live_api = _seed("live-api", "api:888888")
    cli_job = _seed("cli-running", None)

    # Hold lock for live_api to simulate another live server process.
    with JobRunLock(live_api.artifacts.run_lock_path):
        # create_app() alone must NOT recover jobs at build/import time.
        app = create_app(settings, orchestrator=orch)
        assert orch.store.require_job(dead_api.job_id).job_state == JobState.RUNNING

        # Entering lifespan startup hook recovers ONLY dead_api.
        with TestClient(app):
            assert orch.store.require_job(dead_api.job_id).job_state == JobState.FAILED
            assert "INTERRUPTED_BY_RESTART" in (
                orch.store.require_job(dead_api.job_id).failure_reason or ""
            )
            assert orch.store.require_job(live_api.job_id).job_state == JobState.RUNNING
            assert orch.store.require_job(cli_job.job_id).job_state == JobState.RUNNING


def test_unavailable_sandbox_runner_returns_503_and_older_jobs_report_unknown(
    tmp_path: Path,
) -> None:
    # Pass stages.runner directly with a fake availability check (no env var or Docker needed).
    settings = MeshSettings(
        runs_dir=tmp_path,
        db_path=tmp_path / "mesh.db",
        stages={"runner": "mesh.runner:SandboxClaimRunner"},  # type: ignore[arg-type]
    )
    orch = Orchestrator(settings)
    app = create_app(settings, orchestrator=orch)
    app.state.runner_availability_fn = lambda kind: (
        (False, "Docker daemon is unreachable.") if kind == "sandbox" else (True, None)
    )

    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["runner_kind"] == "sandbox"
        assert cfg["runner_available"] is False
        assert "Docker daemon" in cfg["runner_detail"]

        job = orch.create_job("https://arxiv.org/abs/2401.01234")
        orch.extract_job(job.job_id)
        cid = client.get(f"/api/jobs/{job.job_id}/claims").json()["claims"][0]["claim_id"]

        resp = client.post(
            f"/api/jobs/{job.job_id}/approve",
            json={"selected_claim_ids": [cid]},
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == "RUNNER_UNAVAILABLE"
        assert "Docker daemon" in resp.json()["detail"]

        # Older job with runner_kind=None reports "unknown", never "real".
        assert client.get(f"/api/jobs/{job.job_id}").json()["runner_kind"] == "unknown"


def test_replies_overlay_records_runner_kind_and_rejects_cleanly(tmp_path: Path) -> None:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings)
    app = create_app(settings, orchestrator=orch)

    with TestClient(app) as client:
        created = client.post(
            "/api/jobs",
            json={"arxiv_url": "https://arxiv.org/abs/2401.01234", "execute": True},
        )
        job_id = created.json()["job_id"]
        cid = client.get(f"/api/jobs/{job_id}/claims").json()["claims"][0]["claim_id"]

        yaml_body = (
            f'claim_id: "{cid}"\n'
            'extra_flags:\n  - "--seed"\n  - "123"\n'
            'dependency_pins:\n  - "timm==0.9.16"\n'
            'env:\n  CUBLAS_WORKSPACE_CONFIG: ":4096:8"\n'
        )
        sub = client.post(
            f"/api/jobs/{job_id}/overlays",
            headers={"Content-Type": "application/yaml"},
            content=yaml_body,
        )
        assert sub.status_code == 201, sub.text
        ovl_id = sub.json()["overlay_id"]
        assert sub.json()["state"] == "AWAITING_APPROVAL"
        assert sub.json()["runner_kind"] == "unknown"

        app_resp = client.post(
            f"/api/overlays/{ovl_id}/approve",
            headers={"Content-Type": "application/yaml"},
            content="actor: maintainer\n",
        )
        assert app_resp.status_code == 200, app_resp.text
        assert app_resp.json()["state"] == "RERUN_DONE"
        assert app_resp.json()["runner_kind"] == "stub"

        verdicts = client.get(f"/api/jobs/{job_id}/verdicts").json()
        assert verdicts["runner_kind"] == "stub"
        assert verdicts["overlay_verdicts"][0]["runner_kind"] == "stub"

        # Submit and reject a second overlay.
        sub2 = client.post(
            f"/api/jobs/{job_id}/overlays",
            headers={"Content-Type": "application/yaml"},
            content=yaml_body,
        )
        ovl2 = sub2.json()["overlay_id"]
        rej = client.post(
            f"/api/overlays/{ovl2}/reject",
            headers={"Content-Type": "application/yaml"},
            content="actor: maintainer\nreason: not needed\n",
        )
        assert rej.status_code == 200
        assert rej.json()["state"] == "REJECTED"
