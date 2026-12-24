"""Offline tests for missing-dependency detection, opt-in approval, and report labelling."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from mesh.api import create_app
from mesh.contracts import (
    Claim,
    ClaimsFile,
    EnvSnapshot,
    PaperInfo,
    ReasonCode,
    RepoRef,
    Verdict,
    VerdictKind,
)
from mesh.orchestrator import (
    CURRENT_SCHEMA_VERSION,
    MeshSettings,
    Orchestrator,
    RepoPreviewRateLimitError,
    analyze_missing_deps,
    get_schema_version,
)
from mesh.orchestrator.settings import ApiSettings
from mesh.reporter import find_banned_words


def _make_claim(claim_id: str = "arxiv:2401.01234v2#tab1.r1.c1", script: str = "eval.py") -> Claim:
    return Claim.model_validate(
        {
            "schema_version": "1.0",
            "claim_id": claim_id,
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
                "argv": ["python", script],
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


def _claims_file(repo: RepoRef | None = None) -> ClaimsFile:
    return ClaimsFile(
        schema_version="1.0",
        paper=PaperInfo(arxiv_id="2401.01234v2", title="Test Paper"),
        repo=repo or RepoRef(url="https://github.com/example/repo", commit="a" * 40),
        claims=[_make_claim()],
        skipped=[],
        extraction_trace={"model": "stub", "prompt_hash": "0", "tokens": 0, "cost": 0.0},
    )


class _RecordingRunner:
    def __init__(self, packages: dict[str, str]) -> None:
        self.packages = packages
        self.configured_added: list[str] = []

    def configure_job(
        self,
        repo: RepoRef | None,
        job_id: str,
        runs_root: Path,
        *,
        added_dependencies: list[str] | None = None,
    ) -> None:
        del repo, job_id, runs_root
        self.configured_added = list(added_dependencies or [])

    def run(self, claim: Claim, run_config: Any) -> Verdict:
        del run_config
        return Verdict(
            schema_version=claim.schema_version,
            claim_id=claim.claim_id,
            verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
            reason_code=ReasonCode.IN_BAND,
            reported=claim.reported,
            measured_runs=[claim.reported],
            measured_agg=claim.reported,
            delta=0.0,
            tolerance_applied=claim.tolerance,
            commands_run=[list(claim.entry.argv)],
            runs=[],
            env=EnvSnapshot(
                image_digest="sha256:test",
                python="3.10.14",
                packages=dict(self.packages),
                commit="a" * 40,
            ),
            seed=42,
            traceback=None,
            judge_version="0.1.0",
        )


def test_analyze_missing_deps_follows_local_and_classifies_allowlist() -> None:
    files = {
        "requirements.txt": "scikit-learn==1.7.2\n",
        "eval.py": (
            "import os\n"
            "import json\n"
            "import sklearn\n"
            "import scipy\n"
            "import torch\n"
            "import mysterypkg\n"
            "from utils import helper\n"
            "raise SystemExit('must never execute')\n"
        ),
        "utils.py": "import tqdm\nfrom pkg import sub\n",
        "pkg/__init__.py": "",
        "pkg/sub.py": "import yaml\n",
    }

    report = analyze_missing_deps([_make_claim()], lambda path: files.get(path))
    assert report.status == "ok"
    assert report.manifests_found == ("requirements.txt",)
    by_name = {item.import_name: item for item in report.items}
    # Excluded: stdlib (os, json), local (utils, pkg), declared alias (sklearn -> scikit-learn).
    assert set(by_name) == {"mysterypkg", "scipy", "torch", "tqdm", "yaml"}
    assert by_name["scipy"].installable is True
    assert by_name["scipy"].package_spec == "scipy==1.15.3"
    assert by_name["tqdm"].installable is True
    assert by_name["yaml"].package_spec == "PyYAML==6.0.3"
    assert by_name["torch"].installable is False
    assert "download.pytorch.org" in (by_name["torch"].reason or "")
    assert by_name["mysterypkg"].installable is False
    assert report.installable_specs == ["PyYAML==6.0.3", "scipy==1.15.3", "tqdm==4.67.1"]


def test_analyze_missing_deps_reports_error_on_fetch_failure() -> None:
    def failing_reader(_path: str) -> str | None:
        raise RepoPreviewRateLimitError("HTTP 429 rate limited")

    report = analyze_missing_deps([_make_claim()], failing_reader)
    assert report.status == "error"
    assert "429" in (report.error or "")
    assert report.installable_specs == []


def test_api_missing_deps_opt_in_and_report_labelling(tmp_path: Path) -> None:
    settings = MeshSettings(
        runs_dir=tmp_path / "runs",
        db_path=tmp_path / "mesh.db",
        api=ApiSettings(execute_enabled=True),
    )
    runner = _RecordingRunner(packages={"numpy": "2.2.6", "scipy": "1.15.3"})
    orch = Orchestrator(settings, runner=runner)
    app = create_app(settings=settings, orchestrator=orch)
    app.state.auto_run_on_approve = False
    client = TestClient(app)

    job = orch.create_job("https://arxiv.org/abs/2401.01234v2")
    job.artifacts.ensure_dirs()
    job.artifacts.claims_path.write_text(_claims_file().model_dump_json(indent=2), encoding="utf-8")
    checkout = job.artifacts.repo_checkout_dir
    checkout.mkdir(parents=True, exist_ok=True)
    (checkout / "requirements.txt").write_text("numpy==2.2.6\n", encoding="utf-8")
    (checkout / "eval.py").write_text(
        "import numpy\nimport scipy\nimport torch\n", encoding="utf-8"
    )
    orch.store.transition(job.job_id, orch.store.require_job(job.job_id).job_state.EXTRACTING)
    st = orch.store.require_job(job.job_id).job_state
    orch.store.transition(job.job_id, st.AWAITING_APPROVAL)

    resp = client.get(f"/api/jobs/{job.job_id}/missing-deps")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["installable_specs"] == ["scipy==1.15.3"]
    assert any(i["import_name"] == "torch" and not i["installable"] for i in body["items"])

    # Browser must not be allowed to pass package names on approve.
    bad = client.post(
        f"/api/jobs/{job.job_id}/approve",
        json={
            "selected_claim_ids": ["arxiv:2401.01234v2#tab1.r1.c1"],
            "install_missing_deps": True,
            "packages": ["evil==1.0"],
        },
    )
    assert bad.status_code == 422

    # Opt in via server-side analysis only.
    approve = client.post(
        f"/api/jobs/{job.job_id}/approve",
        json={
            "selected_claim_ids": ["arxiv:2401.01234v2#tab1.r1.c1"],
            "install_missing_deps": True,
        },
    )
    assert approve.status_code == 200
    approved_body = approve.json()
    assert approved_body["install_missing_deps"] is True
    assert approved_body["added_dependencies"] == ["scipy==1.15.3"]

    orch.run_job(job.job_id, execute=True)
    assert runner.configured_added == ["scipy==1.15.3"]
    orch.report_job(job.job_id)

    # Single verdicts.json only; no second verdicts file created.
    verdict_files = sorted(p.name for p in job.artifacts.root.glob("verdicts*.json"))
    assert verdict_files == ["verdicts.json"]

    verdicts_resp = client.get(f"/api/jobs/{job.job_id}/verdicts")
    assert verdicts_resp.status_code == 200
    v_body = verdicts_resp.json()
    assert v_body["install_missing_deps"] is True
    assert v_body["added_versions"] == {"scipy": "1.15.3"}

    report_md = job.artifacts.report_md_path.read_text(encoding="utf-8")
    report_html = job.artifacts.report_html_path.read_text(encoding="utf-8")
    assert "Run with added dependencies: scipy==1.15.3" in report_md
    assert "Run with added dependencies:" in report_html
    assert "scipy==1.15.3" in report_html
    assert find_banned_words(report_md) == []
    assert find_banned_words(report_html) == []


def test_missing_deps_error_does_not_block_normal_approval(tmp_path: Path) -> None:
    settings = MeshSettings(
        runs_dir=tmp_path / "runs",
        db_path=tmp_path / "mesh.db",
        api=ApiSettings(execute_enabled=True),
    )
    runner = _RecordingRunner(packages={})
    orch = Orchestrator(settings, runner=runner)
    app = create_app(settings=settings, orchestrator=orch)
    app.state.auto_run_on_approve = False
    client = TestClient(app)

    job = orch.create_job("https://arxiv.org/abs/2401.01234v2")
    job.artifacts.ensure_dirs()
    claims_no_repo = _claims_file().model_copy(update={"repo": None})
    job.artifacts.claims_path.write_text(claims_no_repo.model_dump_json(indent=2), encoding="utf-8")
    orch.store.transition(job.job_id, orch.store.require_job(job.job_id).job_state.EXTRACTING)
    st = orch.store.require_job(job.job_id).job_state
    orch.store.transition(job.job_id, st.AWAITING_APPROVAL)

    check = client.get(f"/api/jobs/{job.job_id}/missing-deps")
    assert check.status_code == 200
    assert check.json()["status"] == "error"

    # Opt-in fails cleanly when lookup errored.
    opt_in = client.post(
        f"/api/jobs/{job.job_id}/approve",
        json={
            "selected_claim_ids": ["arxiv:2401.01234v2#tab1.r1.c1"],
            "install_missing_deps": True,
        },
    )
    assert opt_in.status_code == 400

    # Normal approval (default off) is NOT blocked.
    normal = client.post(
        f"/api/jobs/{job.job_id}/approve",
        json={
            "selected_claim_ids": ["arxiv:2401.01234v2#tab1.r1.c1"],
            "install_missing_deps": False,
        },
    )
    assert normal.status_code == 200
    assert normal.json()["install_missing_deps"] is False
    assert normal.json()["added_dependencies"] == []


def test_migration_v4_to_v5_adds_columns_with_safe_defaults(tmp_path: Path) -> None:
    db_path = tmp_path / "old_v4.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE jobs (
            job_id TEXT PRIMARY KEY,
            arxiv_url TEXT NOT NULL,
            arxiv_id TEXT NOT NULL,
            state TEXT NOT NULL,
            failure_reason TEXT,
            approved INTEGER NOT NULL,
            approved_at TEXT,
            approved_by TEXT,
            dropped_claims INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            artifact_dir TEXT NOT NULL,
            source_kind TEXT NOT NULL DEFAULT 'arxiv',
            source_sha256 TEXT,
            repo_url TEXT,
            confirm_public INTEGER NOT NULL DEFAULT 0,
            selected_claim_ids_json TEXT NOT NULL DEFAULT '[]',
            cancelled INTEGER NOT NULL DEFAULT 0,
            runner_kind TEXT,
            runner_owner TEXT
        )
        """
    )
    conn.execute(
        """
        INSERT INTO jobs (
            job_id, arxiv_url, arxiv_id, state, approved, dropped_claims,
            created_at, updated_at, artifact_dir
        ) VALUES (
            'old-job', 'https://arxiv.org/abs/2401.01234', '2401.01234',
            'REPORTED', 1, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', ?
        )
        """,
        (str(tmp_path / "runs" / "old-job"),),
    )
    conn.execute("PRAGMA user_version = 4")
    conn.commit()
    conn.close()

    settings = MeshSettings(runs_dir=tmp_path / "runs", db_path=db_path)
    orch = Orchestrator(settings)
    assert get_schema_version(orch.store._engine) == CURRENT_SCHEMA_VERSION == 5
    old = orch.store.require_job("old-job")
    assert old.install_missing_deps is False
    assert old.added_dependencies == []
    assert old.added_versions == {}
    assert json.loads(old.added_versions_json) == {}
