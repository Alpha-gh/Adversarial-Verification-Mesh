# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Opt-in live Docker + egress proxy integration test for Phase A dependency install.

Not executed by default CI or the offline 14-test Docker VM suite. To run manually
on an isolated VM with internet access and prebuilt Stage 2 Docker images:

    export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
    MESH_ALLOW_LIVE_PROXY_TESTS=1 MESH_REQUIRE_DOCKER=1 \
      uv run pytest -m network tests/stage2/test_phase_a_proxy_docker.py -v
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from test_sandbox_docker import _assert_no_leftover_resources, _docker_test_resources

from conftest import describe_docker_endpoint, is_docker_available, is_strict_docker_required
from mesh.contracts import (
    Claim,
    EntrySpec,
    NeedsSpec,
    OutputKind,
    OutputSpec,
    PaperRef,
    Provenance,
    ReasonCode,
    RepoRef,
    RunConfig,
    Tolerance,
    ToleranceMode,
    VerdictKind,
)
from mesh.runner import CheckoutResult, SandboxClaimRunner, SandboxConfig, run_in_sandbox

FIXTURE_REPO = Path(__file__).resolve().parents[2] / "fixtures" / "repos" / "toy_phase_a_proxy"

pytestmark = pytest.mark.network


def _require_live_proxy_opt_in() -> None:
    if os.environ.get("MESH_ALLOW_LIVE_PROXY_TESTS") != "1":
        pytest.skip(
            "Set MESH_ALLOW_LIVE_PROXY_TESTS=1 to run live Phase A proxy integration tests."
        )
    if not is_docker_available():
        if is_strict_docker_required():
            pytest.fail(
                "MESH_REQUIRE_DOCKER=1 is set, but Docker daemon is unavailable "
                f"({describe_docker_endpoint()})",
                pytrace=False,
            )
        pytest.skip("Docker daemon is not available")


def _make_claim() -> Claim:
    return Claim(
        schema_version="1.0",
        claim_id="arxiv:2401.01234v2#tab1.r1.c1",
        paper_ref=PaperRef(
            table="Table 1",
            row_label="PhaseAProxyToy",
            column_label="Acc",
            cell_text="91.2",
            cell_unit="percent",
        ),
        dataset="PhaseAProxyToy",
        metric="accuracy",
        reported=0.912,
        reported_resolution=0.001,
        tolerance=Tolerance(mode=ToleranceMode.ABS, value=0.005),
        entry=EntrySpec(
            argv=["/opt/venv/bin/python", "eval.py", "--seed", "42"],
            cwd=".",
            timeout_s=120,
            seed=42,
            deterministic=True,
            output=OutputSpec(kind=OutputKind.REGEX, pattern=r"Test acc: ([0-9.]+)"),
        ),
        needs=NeedsSpec(gpu=False, artifacts=[]),
        provenance=Provenance(model="phase-a-proxy-test", prompt_hash="0" * 16, confidence=1.0),
    )


def _local_checkout_stub(source_dir: Path):
    def _checkout(source: str | Path, commit_sha: str, dest_dir: str | Path) -> CheckoutResult:
        dest = Path(dest_dir)
        for item in source_dir.iterdir():
            if item.is_file():
                (dest / item.name).write_bytes(item.read_bytes())
        return CheckoutResult(
            repo_dir=dest,
            commit_sha=commit_sha,
            source=str(source),
            size_bytes=sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()),
            submodules_enabled=False,
        )

    return _checkout


def test_live_phase_a_proxy_install_verdict_cleanup_and_cache(tmp_path: Path) -> None:
    """Verify real Phase A proxy PyPI install, offline Phase B, verdict, cleanup, and cache."""
    _require_live_proxy_opt_in()

    runs_root = tmp_path / "runs"
    cache_dir = tmp_path / "dep-cache"
    commit_sha = "b" * 40
    repo_url = "https://github.com/example-org/toy-phase-a-proxy"
    allowlist = ["pypi.org", "files.pythonhosted.org", "huggingface.co", "github.com"]

    # 1. Direct sandbox uncached run: installs typing-extensions==4.12.2 via allowlist proxy
    uncached_cfg = SandboxConfig(
        runs_root=runs_root,
        timeout_seconds=120.0,
        phase_a_timeout_seconds=180.0,
        resources=_docker_test_resources(),
        cache_dir=cache_dir,
        allowlist_hosts=tuple(allowlist),
        cache_enabled=True,
    )
    res_uncached = run_in_sandbox(
        FIXTURE_REPO,
        ["/opt/venv/bin/python", "eval.py", "--seed", "42"],
        job_id="phase-a-uncached",
        claim="c1",
        attempt=0,
        config=uncached_cfg,
        repo_revision=commit_sha,
        repo_source=repo_url,
    )
    assert res_uncached.cache_hit is False
    assert res_uncached.cache_key is not None
    assert res_uncached.phase_a_wall_time_seconds > 0.0
    assert res_uncached.exit_code == 0
    stdout_uncached = res_uncached.stdout_path.read_text(encoding="utf-8")
    assert "PHASE_B_NETWORK_BLOCKED=1" in stdout_uncached
    assert "PHASE_A_PKG_OK=/opt/venv/" in stdout_uncached
    assert "Test acc: 0.912" in stdout_uncached
    normalized_pkgs = {line.lower().replace("_", "-") for line in res_uncached.pip_freeze}
    assert "typing-extensions==4.12.2" in normalized_pkgs
    _assert_no_leftover_resources("phase-a-uncached")

    # 2. Full SandboxClaimRunner verdict against warm immutable cache (skips Phase A proxy)
    observed_cache_hits: list[bool] = []
    orig_run = run_in_sandbox

    def _recording_sandbox(*args: Any, **kwargs: Any):
        res = orig_run(*args, **kwargs)
        observed_cache_hits.append(res.cache_hit)
        return res

    runner = SandboxClaimRunner(
        repo=RepoRef(url=repo_url, commit=commit_sha),
        job_id="phase-a-cached-runner",
        runs_root=runs_root,
        sandbox_config=uncached_cfg,
        checkout_fn=_local_checkout_stub(FIXTURE_REPO),
        sandbox_fn=_recording_sandbox,
    )
    run_cfg = RunConfig(
        timeout_s=120,
        n_runs=1,
        cache_dir=str(cache_dir),
        max_cpus=1.0,
        max_mem_mb=1024,
        pids_limit=128,
        allowlist_hosts=allowlist,
        offline_phase_b=True,
    )
    verdict = runner.run(_make_claim(), run_cfg)
    assert observed_cache_hits == [True]
    assert verdict.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert verdict.reason_code == ReasonCode.IN_BAND
    assert verdict.measured_runs == [0.912]
    assert verdict.delta == 0.0
    verdict_pkgs = {k.lower().replace("_", "-"): v for k, v in verdict.env.packages.items()}
    assert verdict_pkgs.get("typing-extensions") == "4.12.2"
    _assert_no_leftover_resources("phase-a-cached-runner")
