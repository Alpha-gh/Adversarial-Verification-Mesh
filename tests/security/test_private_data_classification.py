# Stage 2 · Security & mutation tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Unit tests for narrow PRIVATE_DATA classification in judge and runner."""

from __future__ import annotations

from pathlib import Path

import pytest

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
from mesh.judge import classify_failure
from mesh.runner import SandboxClaimRunner


def _make_claim(*, artifacts: list[str] | None = None) -> Claim:
    return Claim(
        schema_version="1.0",
        claim_id="arxiv:2401.01234v2#tab2.r1.c1",
        paper_ref=PaperRef(
            table="Table 2",
            row_label="PrivateEval",
            column_label="Acc",
            cell_text="91.2",
            cell_unit="percent",
        ),
        dataset="PrivateClinical",
        metric="accuracy",
        reported=0.912,
        reported_resolution=0.001,
        tolerance=Tolerance(mode=ToleranceMode.ABS, value=0.005),
        entry=EntrySpec(
            argv=["python", "eval.py"],
            cwd=".",
            timeout_s=60,
            seed=42,
            deterministic=True,
            output=OutputSpec(kind=OutputKind.REGEX, pattern=r"Test acc: ([0-9.]+)"),
        ),
        needs=NeedsSpec(gpu=False, artifacts=artifacts or []),
        provenance=Provenance(model="test", prompt_hash="0" * 16, confidence=1.0),
    )


def _run_config() -> RunConfig:
    return RunConfig(
        timeout_s=60,
        n_runs=1,
        cache_dir=".mesh-cache",
        max_cpus=1.0,
        max_mem_mb=512,
        pids_limit=64,
        allowlist_hosts=["pypi.org"],
        offline_phase_b=True,
    )


@pytest.mark.parametrize(
    "marker_text",
    [
        "MESH_PRIVATE_DATA: private dataset is not available: data/private.csv",
        "PRIVATE_DATA_REQUIRED: access token needed",
        "Error: missing private dataset for benchmark",
        "RuntimeError: private dataset is unavailable in offline mode",
        "Error: gated dataset requires authentication",
    ],
)
def test_classifier_explicit_private_data_markers_map_to_private_data(marker_text: str) -> None:
    res = classify_failure(exit_code=1, stdout="", stderr=marker_text)
    assert res.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert res.reason_code == ReasonCode.PRIVATE_DATA
    assert res.traceback is None


@pytest.mark.parametrize(
    ("stderr_text", "expected_reason"),
    [
        (
            "Traceback (most recent call last):\n"
            '  File "eval.py", line 4, in <module>\n'
            "    open('data/split.csv')\n"
            "FileNotFoundError: [Errno 2] No such file or directory: 'data/split.csv'",
            ReasonCode.RUNTIME_ERROR,
        ),
        ("Error: missing file checkpoints/model.pt", ReasonCode.RUNTIME_ERROR),
        ("OSError: dataset file not found at /repo/data.csv", ReasonCode.RUNTIME_ERROR),
        (
            "python: can't open file '/repo/eval.py': [Errno 2] No such file or directory",
            ReasonCode.ENTRYPOINT_NOT_FOUND,
        ),
    ],
)
def test_classifier_generic_missing_file_never_maps_to_private_data(
    stderr_text: str, expected_reason: ReasonCode
) -> None:
    res = classify_failure(exit_code=1, stdout="", stderr=stderr_text)
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == expected_reason
    assert res.reason_code != ReasonCode.PRIVATE_DATA


def test_runner_private_scheme_artifact_returns_private_data_without_running(
    tmp_path: Path,
) -> None:
    called = False

    def _fail_if_called(*_args: object, **_kwargs: object) -> object:
        nonlocal called
        called = True
        raise AssertionError("checkout/sandbox must not run for private:// artifacts")

    runner = SandboxClaimRunner(
        repo=RepoRef(url="https://github.com/example-org/repo", commit="a" * 40),
        job_id="job-priv",
        runs_root=tmp_path / "runs",
        checkout_fn=_fail_if_called,  # type: ignore[arg-type]
        sandbox_fn=_fail_if_called,  # type: ignore[arg-type]
    )
    verdict = runner.run(
        _make_claim(artifacts=["private://example-org/clinical/data.csv"]),
        _run_config(),
    )
    assert not called
    assert verdict.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert verdict.reason_code == ReasonCode.PRIVATE_DATA
    assert verdict.traceback is None


def test_runner_disallowed_http_artifact_still_maps_to_dep_install_failed(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "eval.py").write_text("print('Test acc: 0.912')\n", encoding="utf-8")

    from mesh.runner import CheckoutResult

    def _stub_checkout(source: object, commit_sha: str, dest_dir: Path | str) -> CheckoutResult:
        dest = Path(dest_dir)
        eval_text = (src / "eval.py").read_text(encoding="utf-8")
        (dest / "eval.py").write_text(eval_text, encoding="utf-8")
        return CheckoutResult(
            repo_dir=dest,
            commit_sha=commit_sha,
            source=str(source),
            size_bytes=32,
            submodules_enabled=False,
        )

    runner = SandboxClaimRunner(
        repo=RepoRef(url="https://github.com/example-org/repo", commit="a" * 40),
        job_id="job-bad-url",
        runs_root=tmp_path / "runs",
        checkout_fn=_stub_checkout,
    )
    verdict = runner.run(
        _make_claim(artifacts=["https://evil.example.com/weights.bin"]),
        _run_config(),
    )
    assert verdict.verdict == VerdictKind.BUILD_FAILED
    assert verdict.reason_code == ReasonCode.DEP_INSTALL_FAILED
