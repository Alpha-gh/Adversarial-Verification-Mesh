"""Integration tests for source, repo preview, SSE replay, overlays, PaperRef, and benchmark."""

from __future__ import annotations

import io
import json
import urllib.request
from http.client import HTTPMessage
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from mesh.api import create_app
from mesh.contracts import Claim, ClaimsFile, LogLinePayload, PaperRef
from mesh.contracts.export_schema import DEFAULT_SCHEMA_DIR
from mesh.orchestrator import (
    ApiSettings,
    MeshSettings,
    Orchestrator,
    RepoPreviewFetchError,
    read_status_events,
)
from mesh.orchestrator.source_views import (
    _default_raw_github_get,
    _SameHostRedirectHandler,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"
VALID_PDF = FIXTURES_DIR / "sample_arxiv_paper.pdf"
BBOX_CLAIM_FIXTURE = FIXTURES_DIR / "claim_with_paper_bbox.json"
CLAIM_ID = "arxiv:2401.01234v2#tab2.r3.c2"


def _make_client(
    tmp_path: Path,
    *,
    api: ApiSettings | None = None,
) -> tuple[TestClient, Orchestrator]:
    settings = MeshSettings(
        runs_dir=tmp_path,
        db_path=tmp_path / "mesh.db",
        api=api or ApiSettings(),
    )
    orch = Orchestrator(settings)
    return TestClient(create_app(settings, orchestrator=orch)), orch


def _parse_sse_frames(body: str) -> list[dict[str, str]]:
    frames: list[dict[str, str]] = []
    for block in body.strip().split("\n\n"):
        if not block.strip():
            continue
        frame: dict[str, str] = {}
        for line in block.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                frame[key.strip()] = value.strip()
        frames.append(frame)
    return frames


def test_paper_ref_bbox_fixture_and_validation() -> None:
    claim_schema = json.loads(
        (DEFAULT_SCHEMA_DIR / "claim.schema.json").read_text(encoding="utf-8")
    )
    payload = json.loads(BBOX_CLAIM_FIXTURE.read_text(encoding="utf-8"))
    claim = Claim.model_validate(payload)
    jsonschema.validate(instance=payload, schema=claim_schema)

    assert claim.paper_ref.page_number == 4
    assert claim.paper_ref.bbox == (72.5, 410.2, 168.9, 424.8)

    # Legacy claims.json still validates unchanged without page_number/bbox.
    legacy = json.loads((FIXTURES_DIR / "claims.json").read_text(encoding="utf-8"))
    legacy_model = ClaimsFile.model_validate(legacy)
    assert legacy_model.claims[0].paper_ref.page_number is None
    assert legacy_model.claims[0].paper_ref.bbox is None

    # Invalid page_number and degenerate/non-finite bbox are rejected.
    base_ref = {
        "table": "Table 2",
        "row_label": "ResNet-20",
        "column_label": "CIFAR-10",
        "cell_text": "91.2",
        "cell_unit": "percent",
    }
    with pytest.raises(ValidationError):
        PaperRef(**base_ref, page_number=0)
    with pytest.raises(ValidationError):
        PaperRef(**base_ref, bbox=(10.0, 20.0, 10.0, 30.0))
    with pytest.raises(ValidationError):
        PaperRef(**base_ref, bbox=(10.0, 30.0, 20.0, 20.0))
    with pytest.raises(ValidationError):
        PaperRef(**base_ref, bbox=(float("nan"), 0.0, 10.0, 10.0))

    # LogLinePayload additive event model validation.
    log_ok = LogLinePayload(stream="stdout", line="Epoch 1/10: acc=0.912")
    assert log_ok.stream == "stdout"
    with pytest.raises(ValidationError):
        LogLinePayload(stream="invalid", line="oops")  # type: ignore[arg-type]


def test_source_pdf_and_source_tables_endpoints(tmp_path: Path) -> None:
    client, orch = _make_client(tmp_path)

    # PDF-started job streams stored PDF bytes without leaking local paths.
    pdf_job_resp = client.post(
        "/api/jobs/upload",
        files={"file": ("paper.pdf", VALID_PDF.read_bytes(), "application/pdf")},
    )
    assert pdf_job_resp.status_code == 201, pdf_job_resp.text
    pdf_job_id = pdf_job_resp.json()["job_id"]

    pdf_stream = client.get(f"/api/jobs/{pdf_job_id}/source/pdf")
    assert pdf_stream.status_code == 200
    assert pdf_stream.headers["content-type"] == "application/pdf"
    assert pdf_stream.content == VALID_PDF.read_bytes()
    assert str(tmp_path) not in pdf_stream.headers.get("content-disposition", "")

    # URL-started job has no stored PDF -> 404.
    url_job_resp = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"})
    assert url_job_resp.status_code == 201
    url_job_id = url_job_resp.json()["job_id"]

    missing_pdf = client.get(f"/api/jobs/{url_job_id}/source/pdf")
    assert missing_pdf.status_code == 404
    assert missing_pdf.json()["code"] == "NOT_FOUND"

    # Reconstructed table grid fallback from claims.json.
    tables_resp = client.get(f"/api/jobs/{url_job_id}/source/tables")
    assert tables_resp.status_code == 200, tables_resp.text
    tables_body = tables_resp.json()
    assert tables_body["job_id"] == url_job_id
    assert len(tables_body["tables"]) == 1
    grid = tables_body["tables"][0]
    assert grid["label"] == "Table 2"
    assert grid["cells"][0]["claim_id"] == CLAIM_ID

    # Explicit source_tables.json takes precedence when present.
    job = orch.store.require_job(url_job_id)
    explicit_tables = {
        "tables": [
            {
                "table_id": "tab-custom",
                "label": "Table 9",
                "caption": "Custom parsed grid",
                "column_headers": ["Metric"],
                "row_headers": ["Model A"],
                "cells": [
                    {
                        "row": 0,
                        "col": 0,
                        "text": "99.1",
                        "is_bold": True,
                        "claim_id": CLAIM_ID,
                    }
                ],
            }
        ]
    }
    job.artifacts.source_tables_path.write_text(json.dumps(explicit_tables), encoding="utf-8")
    custom_resp = client.get(f"/api/jobs/{url_job_id}/source/tables")
    assert custom_resp.status_code == 200
    assert custom_resp.json()["tables"][0]["table_id"] == "tab-custom"
    assert custom_resp.json()["tables"][0]["cells"][0]["is_bold"] is True


def test_repo_file_preview_security_size_cap_and_binary_rejection(tmp_path: Path) -> None:
    client, orch = _make_client(tmp_path, api=ApiSettings(max_repo_file_bytes=32))

    created = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"})
    assert created.status_code == 201
    job_id = created.json()["job_id"]
    job = orch.store.require_job(job_id)

    checkout = job.artifacts.repo_checkout_dir
    (checkout / "src").mkdir(parents=True, exist_ok=True)
    (checkout / "eval.py").write_bytes(b"print('Test acc: 0.912')\n")
    (checkout / "src" / "long.py").write_bytes(b"x = 1\n" * 20)
    (checkout / "weights.bin").write_bytes(b"\x89PNG\x00\x01\x02\x03")

    # Valid bounded text preview.
    ok = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "eval.py"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["path"] == "eval.py"
    assert body["commit"]
    assert body["repo_url"].startswith("https://github.com/")
    assert body["content"] == "print('Test acc: 0.912')\n"
    assert body["truncated"] is False

    # Size-capped file sets truncated=True.
    capped = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "src/long.py"})
    assert capped.status_code == 200
    assert capped.json()["truncated"] is True
    assert len(capped.json()["content"].encode("utf-8")) <= 32

    # Binary file rejected with 415.
    binary = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "weights.bin"})
    assert binary.status_code == 415
    assert binary.json()["code"] == "BINARY_FILE"

    # Missing file -> 404 FILE_NOT_FOUND.
    missing = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "nope.py"})
    assert missing.status_code == 404
    assert missing.json()["code"] == "FILE_NOT_FOUND"

    # Traversal, absolute, backslash, Windows drive, encoded, and null-byte paths rejected.
    bad_paths = [
        "../secret.txt",
        "src/../../secret.txt",
        "..\\secret.txt",
        "%2e%2e/secret.txt",
        "%252e%252e/secret.txt",
        "/etc/passwd",
        "C:/Windows/win.ini",
        "eval.py\x00.txt",
    ]
    for bad in bad_paths:
        resp = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": bad})
        assert resp.status_code == 400, f"Expected 400 for {bad!r}, got {resp.status_code}"
        assert resp.json()["code"] == "INVALID_PATH"

    # Job with repo=None -> 400 NO_REPO.
    no_repo_job = orch.store.create_job(
        arxiv_url="https://arxiv.org/abs/2401.99999",
        arxiv_id="2401.99999",
        runs_dir=tmp_path,
    )
    claims_no_repo = json.loads((FIXTURES_DIR / "claims.json").read_text(encoding="utf-8"))
    claims_no_repo["repo"] = None
    no_repo_job.artifacts.claims_path.write_text(json.dumps(claims_no_repo), encoding="utf-8")
    no_repo_resp = client.get(
        f"/api/jobs/{no_repo_job.job_id}/repo/file", params={"path": "eval.py"}
    )
    assert no_repo_resp.status_code == 400
    assert no_repo_resp.json()["code"] == "NO_REPO"


def test_events_sse_full_replay_and_last_event_id_reconnect(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    created = client.post(
        "/api/jobs",
        json={"arxiv_url": "https://arxiv.org/abs/2401.01234", "execute": True},
    )
    assert created.status_code == 201
    job_id = created.json()["job_id"]

    # Full replay from seq 0.
    full = client.get(f"/api/jobs/{job_id}/events/stream")
    assert full.status_code == 200
    assert "text/event-stream" in full.headers["content-type"]
    frames = _parse_sse_frames(full.text)
    assert [int(f["id"]) for f in frames] == [1, 2, 3, 4, 5]
    assert frames[0]["event"] == "phase_started"
    assert json.loads(frames[4]["data"])["type"] == "verdict_ready"

    # Reconnect replay using Last-Event-ID header.
    replayed = client.get(
        f"/api/jobs/{job_id}/events/stream",
        headers={"Last-Event-ID": "3"},
    )
    assert replayed.status_code == 200
    replay_frames = _parse_sse_frames(replayed.text)
    assert [int(f["id"]) for f in replay_frames] == [4, 5]

    # Invalid Last-Event-ID -> 400.
    bad_id = client.get(
        f"/api/jobs/{job_id}/events/stream",
        headers={"Last-Event-ID": "not-an-int"},
    )
    assert bad_id.status_code == 400
    assert bad_id.json()["code"] == "BAD_REQUEST"

    # Existing polling endpoint stays intact.
    polled = client.get(f"/api/jobs/{job_id}/events?since_seq=3")
    assert polled.status_code == 200
    assert [e["seq"] for e in polled.json()["events"]] == [4, 5]


def test_overlay_server_persistence_append_only_and_verdict_linkage(tmp_path: Path) -> None:
    client, orch = _make_client(tmp_path)
    created = client.post(
        "/api/jobs",
        json={"arxiv_url": "https://arxiv.org/abs/2401.01234", "execute": True},
    )
    assert created.status_code == 201
    job_id = created.json()["job_id"]
    job = orch.store.require_job(job_id)

    orig_verdicts_bytes = job.artifacts.verdicts_path.read_bytes()

    raw_yaml = (
        f'claim_id: "{CLAIM_ID}"\n'
        'extra_flags: ["--device", "cpu"]\n'
        'dependency_pins: ["torch==2.3.1"]\n'
        "env:\n"
        '  MY_API_KEY: "super-secret"\n'
    )
    submitted = client.post(
        f"/api/jobs/{job_id}/overlays",
        content=raw_yaml.encode("utf-8"),
        headers={"Content-Type": "application/yaml"},
    )
    assert submitted.status_code == 201, submitted.text
    ovl_id = submitted.json()["overlay_id"]
    assert submitted.json()["original_verdict_ref"] == f"verdicts.json#{CLAIM_ID}"
    assert submitted.json()["new_verdict_ref"] is None
    assert submitted.json()["env_vars"]["MY_API_KEY"] == "[REDACTED]"

    log_before = job.artifacts.status_log_path.read_bytes()

    approved = client.post(
        f"/api/overlays/{ovl_id}/approve",
        content=b"actor: maintainer\n",
        headers={"Content-Type": "text/yaml"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "RERUN_DONE"
    assert approved.json()["new_verdict_ref"] == f"overlays/{ovl_id}/verdict.json#{CLAIM_ID}"

    # Append-only status log: earlier lines are byte-identical.
    log_after = job.artifacts.status_log_path.read_bytes()
    assert log_after.startswith(log_before)
    assert len(log_after) > len(log_before)
    assert len(read_status_events(job.artifacts.status_log_path)) == 4
    assert "super-secret" not in log_after.decode("utf-8")

    # Original verdicts.json is byte-identical.
    assert job.artifacts.verdicts_path.read_bytes() == orig_verdicts_bytes

    # Fresh Orchestrator/TestClient proves server-side persistence across restarts.
    fresh_client, _ = _make_client(tmp_path)
    overlays_view = fresh_client.get(f"/api/jobs/{job_id}/overlays")
    assert overlays_view.status_code == 200
    assert overlays_view.json()["overlays"][0]["overlay_id"] == ovl_id
    assert len(overlays_view.json()["status_log"]) == 4

    verdicts_view = fresh_client.get(f"/api/jobs/{job_id}/verdicts")
    assert verdicts_view.status_code == 200
    ov_links = verdicts_view.json()["overlay_verdicts"]
    assert len(ov_links) == 1
    assert ov_links[0]["overlay_id"] == ovl_id
    assert ov_links[0]["claim_id"] == CLAIM_ID
    assert ov_links[0]["verdict"]["claim_id"] == CLAIM_ID


def test_benchmark_endpoint_empty_and_populated_with_na(tmp_path: Path) -> None:
    empty_client, _ = _make_client(tmp_path)
    empty = empty_client.get("/api/benchmark")
    assert empty.status_code == 200
    assert empty.json() == {
        "metrics": None,
        "confusion_matrix": None,
        "cases": [],
        "ran_at": None,
        "is_demo": False,
    }

    report_path = tmp_path / "eval" / "eval_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_payload = {
        "mode": "fixture_self_test",
        "metrics": {
            "true_mismatch_recall": "n/a",
            "false_alarm_rate": 0.0,
            "build_recovery_rate": 1.0,
            "mean_cost_usd": "n/a",
            "mean_wall_s": 12.5,
            "confusion_matrix": {
                "MATCH_WITHIN_TOLERANCE": {
                    "MATCH_WITHIN_TOLERANCE": 1,
                    "MISMATCH": 0,
                    "BUILD_FAILED": 0,
                    "UNVERIFIABLE_NO_ARTIFACTS": 0,
                }
            },
        },
        "cases": [{"case_id": "case_01", "verdict_match": True}],
    }
    report_path.write_text(json.dumps(report_payload), encoding="utf-8")

    pop = empty_client.get("/api/benchmark")
    assert pop.status_code == 200, pop.text
    body = pop.json()
    assert body["metrics"] == {
        "true_mismatch_recall": "n/a",
        "false_alarm_rate": 0.0,
        "build_recovery_rate": 1.0,
        "mean_cost_usd": "n/a",
        "mean_runtime_s": 12.5,
    }
    assert body["cases"][0]["case_id"] == "case_01"
    assert body["ran_at"] is not None
    assert body["is_demo"] is False


def test_repo_file_preview_pre_stage2_github_fallback(tmp_path: Path) -> None:
    settings = MeshSettings(
        runs_dir=tmp_path,
        db_path=tmp_path / "mesh.db",
        api=ApiSettings(max_repo_file_bytes=20),
    )
    orch = Orchestrator(settings)
    app = create_app(settings, orchestrator=orch)
    client = TestClient(app)

    created = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"})
    assert created.status_code == 201
    job_id = created.json()["job_id"]
    job = orch.store.require_job(job_id)
    assert not job.artifacts.repo_checkout_dir.exists()

    claims = json.loads(job.artifacts.claims_path.read_text(encoding="utf-8"))
    pinned_sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
    claims["repo"] = {"url": "https://github.com/Tiiiger/SGC", "commit": pinned_sha}
    job.artifacts.claims_path.write_text(json.dumps(claims), encoding="utf-8")

    requested_urls: list[str] = []
    responses: dict[str, tuple[int, bytes]] = {
        "citation.py": (200, b"print('ok')\n"),
        "long.py": (200, "x = 'éééééééééé'\n".encode()),
        "weights.bin": (200, b"\x00\x01\x02\x03"),
        "missing.py": (404, b""),
        "limited.py": (429, b""),
        "broken.py": (500, b""),
    }

    def fake_get(url: str, max_bytes: int) -> tuple[int, bytes]:
        requested_urls.append(url)
        filename = url.rsplit("/", 1)[-1]
        status, payload = responses[filename]
        return status, payload[: max_bytes + 1]

    app.state.repo_file_http_get = fake_get

    # Valid single-file fetch at the pinned commit.
    ok = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "citation.py"})
    assert ok.status_code == 200, ok.text
    assert requested_urls == [
        f"https://raw.githubusercontent.com/Tiiiger/SGC/{pinned_sha}/citation.py"
    ]
    assert ok.json()["content"] == "print('ok')\n"
    assert ok.json()["truncated"] is False
    assert ok.json()["commit"] == pinned_sha

    # Truncates cleanly without corrupting split UTF-8 code points.
    capped = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "long.py"})
    assert capped.status_code == 200
    assert capped.json()["truncated"] is True
    assert len(capped.json()["content"].encode("utf-8")) <= 20

    # Binary rejected.
    binary = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "weights.bin"})
    assert binary.status_code == 415
    assert binary.json()["code"] == "BINARY_FILE"

    # Missing, rate-limited, and upstream error mapping.
    missing = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "missing.py"})
    assert missing.status_code == 404
    assert missing.json()["code"] == "FILE_NOT_FOUND"

    limited = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "limited.py"})
    assert limited.status_code == 429
    assert limited.json()["code"] == "RATE_LIMITED"

    broken = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "broken.py"})
    assert broken.status_code == 502
    assert broken.json()["code"] == "UPSTREAM_ERROR"

    # Traversal rejected before any GitHub request is issued.
    before_count = len(requested_urls)
    bad = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "../secret.py"})
    assert bad.status_code == 400
    assert bad.json()["code"] == "INVALID_PATH"
    assert len(requested_urls) == before_count

    # Invalid commit SHA rejected.
    claims["repo"] = {"url": "https://github.com/Tiiiger/SGC", "commit": "main"}
    job.artifacts.claims_path.write_text(json.dumps(claims), encoding="utf-8")
    bad_sha = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "citation.py"})
    assert bad_sha.status_code == 400
    assert bad_sha.json()["code"] == "INVALID_COMMIT"

    # Non-GitHub repository URL rejected.
    claims["repo"] = {"url": "https://gitlab.com/org/repo", "commit": pinned_sha}
    job.artifacts.claims_path.write_text(json.dumps(claims), encoding="utf-8")
    bad_url = client.get(f"/api/jobs/{job_id}/repo/file", params={"path": "citation.py"})
    assert bad_url.status_code == 400
    assert bad_url.json()["code"] == "INVALID_URL"


def test_raw_github_fetcher_sends_no_auth_and_blocks_cross_host_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "should-never-be-sent")
    captured_requests: list[urllib.request.Request] = []

    class _FakeResp:
        status = 200

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, n: int) -> bytes:
            assert n == 17
            return b"hello"

    class _FakeOpener:
        def open(self, req: urllib.request.Request, timeout: float = 15.0) -> _FakeResp:
            captured_requests.append(req)
            return _FakeResp()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_handlers: _FakeOpener())

    status, body = _default_raw_github_get(
        "https://raw.githubusercontent.com/Tiiiger/SGC/abcdef1/citation.py",
        16,
    )
    assert status == 200
    assert body == b"hello"
    assert len(captured_requests) == 1
    sent_headers = {k.lower(): v for k, v in captured_requests[0].header_items()}
    assert "authorization" not in sent_headers
    assert "should-never-be-sent" not in json.dumps(sent_headers)

    # Disallowed initial host rejected before opening.
    with pytest.raises(RepoPreviewFetchError):
        _default_raw_github_get("https://evil.example/file.py", 16)

    # Cross-host and HTTP downgrade redirects rejected.
    handler = _SameHostRedirectHandler()
    origin_req = urllib.request.Request(
        "https://raw.githubusercontent.com/Tiiiger/SGC/abcdef1/citation.py"
    )
    for bad_target in (
        "https://evil.example/redirect.py",
        "http://raw.githubusercontent.com/Tiiiger/SGC/abcdef1/citation.py",
        "https://raw.githubusercontent.com.evil.example/file.py",
    ):
        with pytest.raises(RepoPreviewFetchError):
            handler.redirect_request(
                origin_req,
                io.BytesIO(b""),
                302,
                "Found",
                HTTPMessage(),
                bad_target,
            )


def test_job_status_reports_tokens_strictly_from_claims_json(tmp_path: Path) -> None:
    client, orch = _make_client(tmp_path)
    created = client.post("/api/jobs", json={"arxiv_url": "https://arxiv.org/abs/2401.01234"})
    assert created.status_code == 201
    job_id = created.json()["job_id"]
    job = orch.store.require_job(job_id)

    # Stub claims.json records 1240 tokens -> reported directly.
    assert created.json()["budget"]["llm_tokens_used"] == 1240

    # Zero tokens in claims.json stays 0 (never reads any cache).
    claims = json.loads(job.artifacts.claims_path.read_text(encoding="utf-8"))
    claims["extraction_trace"]["tokens"] = 0
    claims["extraction_trace"]["cost"] = 0.0
    job.artifacts.claims_path.write_text(json.dumps(claims), encoding="utf-8")
    zero_resp = client.get(f"/api/jobs/{job_id}")
    assert zero_resp.status_code == 200
    assert zero_resp.json()["budget"]["llm_tokens_used"] == 0
    assert zero_resp.json()["budget"]["llm_cost_usd"] == 0.0

    # Boolean values in malformed JSON are ignored rather than coerced to 1.
    claims["extraction_trace"]["tokens"] = True
    claims["extraction_trace"]["cost"] = False
    job.artifacts.claims_path.write_text(json.dumps(claims), encoding="utf-8")
    bool_resp = client.get(f"/api/jobs/{job_id}")
    assert bool_resp.status_code == 200
    assert bool_resp.json()["budget"]["llm_tokens_used"] == 0
    assert bool_resp.json()["budget"]["llm_cost_usd"] == 0.0
