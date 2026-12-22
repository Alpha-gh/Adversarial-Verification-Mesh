"""Integration tests for the FastAPI wrapper using TestClient."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mesh.api import create_app
from mesh.orchestrator import MeshSettings, Orchestrator


def _make_client(tmp_path: Path) -> tuple[TestClient, Orchestrator]:
    settings = MeshSettings(runs_dir=tmp_path, db_path=tmp_path / "mesh.db")
    orch = Orchestrator(settings)
    app = create_app(settings, orchestrator=orch)
    return TestClient(app), orch


def test_api_rejects_invalid_url(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    resp = client.post("/api/jobs", json={"arxiv_url": "https://gitlab.com/org/repo"})
    assert resp.status_code == 400
    assert resp.json()["code"] == "NOT_ARXIV"


def test_api_create_status_and_report_lifecycle(tmp_path: Path) -> None:
    client, orch = _make_client(tmp_path)

    created = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"})
    assert created.status_code == 201, created.text
    payload = created.json()
    job_id = payload["job_id"]
    assert payload["state"] == "AWAITING_APPROVAL"
    assert payload["approved"] is False
    assert len(payload["trace"]) >= 3

    status = client.get(f"/api/jobs/{job_id}")
    assert status.status_code == 200
    assert status.json()["job_id"] == job_id

    missing = client.get("/api/jobs/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["code"] == "JOB_NOT_FOUND"

    not_ready = client.get(f"/api/jobs/{job_id}/report")
    assert not_ready.status_code == 409
    assert not_ready.json()["code"] == "BAD_STATE"

    # Explicitly approve, run, and report via orchestrator, then fetch both formats.
    orch.approve_job(job_id, approved_by="test")
    orch.run_job(job_id, execute=True)
    orch.report_job(job_id)

    md_resp = client.get(f"/api/jobs/{job_id}/report?format=md")
    assert md_resp.status_code == 200
    assert "Reproducibility Diff:" in md_resp.text
    assert "Source**:" in md_resp.text

    html_resp = client.get(f"/api/jobs/{job_id}/report?format=html")
    assert html_resp.status_code == 200
    assert "<html" in html_resp.text
