"""Integration and unit tests for the evaluation harness, metrics, and PDF/URL parity."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mesh.cli import app
from mesh.contracts import BenchmarkCategory, ClaimsFile, VerdictKind, VerdictsFile
from mesh.eval import (
    NA,
    SELF_TEST_DISCLAIMER,
    BenchmarkLoadError,
    CaseResult,
    compute_eval_metrics,
    compute_stage1_precision_recall,
    load_benchmark_cases,
    run_evaluation,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_DIR = REPO_ROOT / "benchmark" / "cases"
CLAIMS_FIXTURE = REPO_ROOT / "fixtures" / "claims.json"
VALID_PDF = REPO_ROOT / "fixtures" / "sample_arxiv_paper.pdf"


def test_loader_validates_all_example_cases_and_rejects_invalid(tmp_path: Path) -> None:
    cases = load_benchmark_cases(CASES_DIR)
    assert len(cases) == 6
    expected_kinds = {case.expected_verdict for case in cases}
    assert expected_kinds == set(VerdictKind)

    bad_dir = tmp_path / "bad_cases"
    bad_dir.mkdir()
    (bad_dir / "bad.yaml").write_text("schema_version: '1.0'\ncase_id: x\n", encoding="utf-8")
    with pytest.raises(BenchmarkLoadError):
        load_benchmark_cases(bad_dir)


def test_metrics_hand_computed_example_and_confusion_matrix() -> None:
    results = [
        # valid_control correctly MATCH -> clean
        CaseResult(
            case_id="c1",
            category=BenchmarkCategory.VALID_CONTROL.value,
            expected_verdict="MATCH_WITHIN_TOLERANCE",
            expected_reason_code="IN_BAND",
            actual_verdict="MATCH_WITHIN_TOLERANCE",
            actual_reason_code="IN_BAND",
            verdict_match=True,
            reason_match=True,
            infra_failed=False,
            wall_s=10.0,
            cost_usd=0.01,
        ),
        # valid_control FALSE ALARM (labelled MISMATCH) -> clean
        CaseResult(
            case_id="c2",
            category=BenchmarkCategory.VALID_CONTROL.value,
            expected_verdict="MATCH_WITHIN_TOLERANCE",
            expected_reason_code="IN_BAND",
            actual_verdict="MISMATCH",
            actual_reason_code="OUTSIDE_BAND",
            verdict_match=False,
            reason_match=False,
            infra_failed=False,
            wall_s=20.0,
            cost_usd=0.03,
        ),
        # expected MISMATCH correctly labelled MISMATCH -> clean
        CaseResult(
            case_id="c3",
            category=BenchmarkCategory.SEEDED_ERROR.value,
            expected_verdict="MISMATCH",
            expected_reason_code="OUTSIDE_BAND",
            actual_verdict="MISMATCH",
            actual_reason_code="OUTSIDE_BAND",
            verdict_match=True,
            reason_match=True,
            infra_failed=False,
            wall_s=30.0,
            cost_usd=0.02,
        ),
        # expected MISMATCH mislabelled BUILD_FAILED -> NOT clean
        CaseResult(
            case_id="c4",
            category=BenchmarkCategory.SEEDED_ERROR.value,
            expected_verdict="MISMATCH",
            expected_reason_code="OUTSIDE_BAND",
            actual_verdict="BUILD_FAILED",
            actual_reason_code="IMPORT_ERROR",
            verdict_match=False,
            reason_match=False,
            infra_failed=False,
            wall_s=4.0,
            cost_usd=0.02,
        ),
        # expected UNVERIFIABLE hit an infra failure -> NOT clean
        CaseResult(
            case_id="c5",
            category=BenchmarkCategory.SEEDED_ERROR.value,
            expected_verdict="UNVERIFIABLE_NO_ARTIFACTS",
            expected_reason_code="TIMEOUT",
            actual_verdict=None,
            actual_reason_code=None,
            verdict_match=False,
            reason_match=False,
            infra_failed=True,
            wall_s=None,
            cost_usd=None,
        ),
    ]

    metrics = compute_eval_metrics(results)
    # 1 of 2 expected MISMATCH matched -> 0.5
    assert metrics.true_mismatch_recall == pytest.approx(0.5)
    # 1 of 2 valid_control labelled MISMATCH -> 0.5
    assert metrics.false_alarm_rate == pytest.approx(0.5)
    # 3 of 5 clean (c1, c2, c3; c4 is BUILD_FAILED, c5 is infra_failed) -> 0.6
    assert metrics.build_recovery_rate == pytest.approx(0.6)
    # mean wall = (10+20+30+4)/4 = 16.0; mean cost = (0.01+0.03+0.02+0.02)/4 = 0.02
    assert metrics.mean_wall_s == pytest.approx(16.0)
    assert metrics.mean_cost_usd == pytest.approx(0.02)
    assert metrics.confusion_matrix["MATCH_WITHIN_TOLERANCE"]["MATCH_WITHIN_TOLERANCE"] == 1
    assert metrics.confusion_matrix["MATCH_WITHIN_TOLERANCE"]["MISMATCH"] == 1
    assert metrics.confusion_matrix["MISMATCH"]["MISMATCH"] == 1
    assert metrics.confusion_matrix["MISMATCH"]["BUILD_FAILED"] == 1


def test_metrics_zero_denominators_report_na() -> None:
    empty = compute_eval_metrics([])
    assert empty.true_mismatch_recall == NA
    assert empty.false_alarm_rate == NA
    assert empty.build_recovery_rate == NA
    assert empty.mean_cost_usd == NA
    assert empty.mean_wall_s == NA

    only_build_failed = [
        CaseResult(
            case_id="only_bf",
            category=BenchmarkCategory.SEEDED_ERROR.value,
            expected_verdict="BUILD_FAILED",
            expected_reason_code="IMPORT_ERROR",
            actual_verdict="BUILD_FAILED",
            actual_reason_code="IMPORT_ERROR",
            verdict_match=True,
            reason_match=True,
            infra_failed=False,
            wall_s=None,
            cost_usd=None,
        )
    ]
    partial = compute_eval_metrics(only_build_failed)
    assert partial.true_mismatch_recall == NA
    assert partial.false_alarm_rate == NA
    assert partial.build_recovery_rate == pytest.approx(0.0)
    assert partial.mean_cost_usd == NA
    assert partial.mean_wall_s == NA


def test_stage1_precision_recall_hook() -> None:
    base_file = ClaimsFile.model_validate_json(CLAIMS_FIXTURE.read_text(encoding="utf-8"))
    c1 = base_file.claims[0]
    c2 = c1.model_copy(
        update={
            "claim_id": "arxiv:2401.01234v2#tab9.r1.c1",
            "paper_ref": c1.paper_ref.model_copy(update={"table": "Table 9"}),
        }
    )
    s1 = compute_stage1_precision_recall(extracted_claims=[c1, c2], gold_claims=[c1])
    assert s1.matched == 1
    assert s1.precision == pytest.approx(0.5)
    assert s1.recall == pytest.approx(1.0)

    empty_s1 = compute_stage1_precision_recall(extracted_claims=[], gold_claims=[])
    assert empty_s1.precision == NA
    assert empty_s1.recall == NA


def test_self_test_harness_writes_reports_with_disclaimer(tmp_path: Path) -> None:
    out_dir = tmp_path / "eval_out"
    report = run_evaluation(CASES_DIR, self_test=True, output_dir=out_dir)

    assert report.mode == "fixture_self_test"
    assert report.disclaimer == SELF_TEST_DISCLAIMER
    assert report.metrics.true_mismatch_recall == pytest.approx(1.0)
    assert report.metrics.false_alarm_rate == pytest.approx(0.0)
    assert report.metrics.build_recovery_rate == pytest.approx(4 / 6)

    json_path = out_dir / "eval_report.json"
    md_path = out_dir / "eval_report.md"
    assert json_path.is_file()
    assert md_path.is_file()

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert "SELF-TEST" in payload["disclaimer"]
    assert "SELF-TEST" in md_path.read_text(encoding="utf-8")


def test_cli_eval_prints_metrics_and_writes_reports(tmp_path: Path) -> None:
    runner = CliRunner()
    out_dir = tmp_path / "cli_eval"
    result = runner.invoke(
        app,
        [
            "eval",
            "--cases-dir",
            str(CASES_DIR),
            "--output-dir",
            str(out_dir),
            "--limit",
            "3",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "HARNESS SELF-TEST ONLY" in result.output
    assert "True Mismatch Recall:" in result.output
    assert "False Alarm Rate:" in result.output
    assert "Build Recovery Rate:" in result.output
    assert "Mean Cost / Claim (USD):" in result.output
    assert "Mean Runtime / Claim (s):" in result.output
    assert (out_dir / "eval_report.json").is_file()
    assert (out_dir / "eval_report.md").is_file()


def test_pdf_and_url_jobs_produce_identical_verdicts_on_stubs(tmp_path: Path) -> None:
    runner = CliRunner()

    url_res = runner.invoke(
        app,
        [
            "all",
            "https://arxiv.org/abs/2401.01234v2",
            "--execute",
            "--runs-dir",
            str(tmp_path / "url"),
        ],
    )
    assert url_res.exit_code == 0, url_res.output
    url_dir = Path(url_res.output.strip())

    pdf_res = runner.invoke(
        app,
        [
            "all",
            "--pdf",
            str(VALID_PDF),
            "--execute",
            "--runs-dir",
            str(tmp_path / "pdf"),
        ],
    )
    assert pdf_res.exit_code == 0, pdf_res.output
    pdf_dir = Path(pdf_res.output.strip())

    url_verdicts = VerdictsFile.model_validate_json(
        (url_dir / "verdicts.json").read_text(encoding="utf-8")
    )
    pdf_verdicts = VerdictsFile.model_validate_json(
        (pdf_dir / "verdicts.json").read_text(encoding="utf-8")
    )

    def _signature(vf: VerdictsFile) -> list[tuple[object, ...]]:
        return [
            (
                v.claim_id,
                v.verdict,
                v.reason_code,
                v.reported,
                tuple(v.measured_runs),
                v.measured_agg,
                v.delta,
            )
            for v in vf.verdicts
        ]

    assert _signature(pdf_verdicts) == _signature(url_verdicts)


def test_eval_uses_canonical_contract_verdict_names() -> None:
    from mesh.eval.metrics import VERDICT_ORDER

    names = [kind.value for kind in VERDICT_ORDER]
    assert names == [
        "MATCH_WITHIN_TOLERANCE",
        "MISMATCH",
        "BUILD_FAILED",
        "UNVERIFIABLE_NO_ARTIFACTS",
    ]
    assert "BUILD_FAILURE" not in names
    assert "UNVERIFIABLE" not in names

    metrics = compute_eval_metrics([])
    assert set(metrics.confusion_matrix.keys()) == set(names)
    for row in metrics.confusion_matrix.values():
        assert set(row.keys()) == set(names)


def test_registry_runner_configures_local_git_repo_and_errors_without_commit(
    tmp_path: Path,
) -> None:
    import subprocess

    import yaml

    from mesh.contracts import (
        EnvSnapshot,
        ReasonCode,
        RepoRef,
        RunConfig,
        Verdict,
        VerdictKind,
    )
    from mesh.judge import JUDGE_VERSION

    # 1) Create a local git repo with one real commit.
    git_repo = tmp_path / "repos" / "mut_git_ok"
    git_repo.mkdir(parents=True)
    (git_repo / "eval.py").write_text("print('Test acc: 0.912')\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=git_repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=git_repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=git_repo, check=True)
    subprocess.run(["git", "add", "eval.py"], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=git_repo, check=True)
    expected_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=git_repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    # 2) Create a plain local directory with NO git commit.
    plain_repo = tmp_path / "repos" / "mut_no_git"
    plain_repo.mkdir(parents=True)
    (plain_repo / "eval.py").write_text("print('Test acc: 0.912')\n", encoding="utf-8")

    # 3) Write three cases: git repo, plain dir without commit, and remote URL string.
    cases_dir = tmp_path / "cases"
    cases_dir.mkdir()
    base_claim = yaml.safe_load(
        (CASES_DIR / "case_01_valid_control_match.yaml").read_text(encoding="utf-8")
    )["claim"]

    def _write_case(case_id: str, repo_value: str) -> None:
        payload = {
            "schema_version": "1.0",
            "case_id": case_id,
            "description": case_id,
            "category": "valid_control",
            "repo": repo_value,
            "claim": base_claim,
            "mutation": None,
            "expected_verdict": "MATCH_WITHIN_TOLERANCE",
            "expected_reason_code": "IN_BAND",
        }
        (cases_dir / f"{case_id}.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")

    _write_case("01_git_ok", str(git_repo))
    _write_case("02_no_git", str(plain_repo))
    _write_case("03_remote_url", "https://github.com/example-org/repo")

    configured: list[tuple[RepoRef, str, Path]] = []

    class _ConfigurableRunner:
        def configure_job(self, repo: RepoRef | None, job_id: str, runs_root: Path) -> None:
            assert repo is not None
            configured.append((repo, job_id, runs_root))

        def run(self, claim: object, run_config: RunConfig) -> Verdict:
            return Verdict(
                schema_version="1.0",
                claim_id=base_claim["claim_id"],
                verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
                reason_code=ReasonCode.IN_BAND,
                reported=0.885,
                measured_runs=[0.885],
                measured_agg=0.885,
                delta=0.0,
                tolerance_applied=None,
                commands_run=[],
                runs=[],
                env=EnvSnapshot(
                    image_digest="none",
                    python="3.11",
                    packages={},
                    commit=expected_sha,
                ),
                seed=42,
                traceback=None,
                judge_version=JUDGE_VERSION,
            )

    runs_dir = tmp_path / "runs"
    run_cfg = RunConfig(
        timeout_s=60,
        n_runs=1,
        cache_dir=str(tmp_path / "cache"),
        max_cpus=1.0,
        max_mem_mb=512,
        pids_limit=64,
        allowlist_hosts=[],
        offline_phase_b=True,
    )
    report = run_evaluation(
        cases_dir,
        runner=_ConfigurableRunner(),  # type: ignore[arg-type]
        run_config=run_cfg,
        self_test=False,
        runs_dir=runs_dir,
        output_dir=tmp_path / "out",
    )

    assert report.mode == "registry_runner"
    # Only the local git directory triggered configure_job.
    assert len(configured) == 1
    repo_ref, job_id, root = configured[0]
    assert repo_ref == RepoRef(url=str(git_repo.resolve()), commit=expected_sha.lower())
    assert job_id == "eval-01_git_ok"
    assert root == runs_dir

    by_id = {c.case_id: c for c in report.cases}
    assert by_id["01_git_ok"].infra_failed is False
    assert by_id["01_git_ok"].actual_verdict == "MATCH_WITHIN_TOLERANCE"
    # Local dir with no git commit yields clear per-case infra failure.
    assert by_id["02_no_git"].infra_failed is True
    assert "no git commit" in by_id["02_no_git"].detail
    # Remote URL skipped SHA resolution cleanly (behaviour unchanged).
    assert by_id["03_remote_url"].infra_failed is False

    # Unpriced registry_runner mode must report cost as None / "n/a" / "cost not configured".
    assert by_id["01_git_ok"].cost_usd is None
    assert by_id["03_remote_url"].cost_usd is None
    assert report.metrics.mean_cost_usd == NA
    assert report.metrics.mean_wall_s != NA
    md = (tmp_path / "out" / "eval_report.md").read_text(encoding="utf-8")
    assert "| Mean Cost / Claim (USD) | cost not configured | tokens not recorded |" in md
    assert "| Mean Cost / Claim (USD) | 0.0000" not in md


def test_unconfigured_cost_reports_tokens_used_instead_of_zero(tmp_path: Path) -> None:
    from mesh.contracts import EnvSnapshot, ReasonCode, RunConfig, Verdict, VerdictKind
    from mesh.eval import EvalReport
    from mesh.judge import JUDGE_VERSION

    # 1) Hand-computed metrics with cost_usd=None and explicit tokens_used.
    case_results = [
        CaseResult(
            case_id="t1",
            category=BenchmarkCategory.VALID_CONTROL.value,
            expected_verdict="MATCH_WITHIN_TOLERANCE",
            expected_reason_code="IN_BAND",
            actual_verdict="MATCH_WITHIN_TOLERANCE",
            actual_reason_code="IN_BAND",
            verdict_match=True,
            reason_match=True,
            infra_failed=False,
            wall_s=4.0,
            cost_usd=None,
            tokens_used=1200,
        ),
        CaseResult(
            case_id="t2",
            category=BenchmarkCategory.SEEDED_ERROR.value,
            expected_verdict="MISMATCH",
            expected_reason_code="OUTSIDE_BAND",
            actual_verdict="MISMATCH",
            actual_reason_code="OUTSIDE_BAND",
            verdict_match=True,
            reason_match=True,
            infra_failed=False,
            wall_s=6.0,
            cost_usd=None,
            tokens_used=1800,
        ),
    ]
    hand_metrics = compute_eval_metrics(case_results)
    assert hand_metrics.mean_cost_usd == NA
    assert hand_metrics.mean_wall_s == pytest.approx(5.0)
    assert hand_metrics.total_tokens_used == 3000
    assert hand_metrics.mean_tokens_used == pytest.approx(1500.0)

    hand_md = EvalReport(
        mode="registry_runner",
        disclaimer=None,
        metrics=hand_metrics,
        cases=case_results,
    ).to_markdown()
    assert (
        "| Mean Cost / Claim (USD) | cost not configured "
        "| tokens used: 3000 total (1500.0000 mean / claim) |"
    ) in hand_md
    assert "| Mean Runtime / Claim (s) | 5.0000 |" in hand_md
    assert "| t1 |" in hand_md and "| 1200 | n/a |" in hand_md
    assert "| t2 |" in hand_md and "| 1800 | n/a |" in hand_md

    # 2) run_evaluation passes tokens_by_case through in registry_runner mode.
    class _FixedRunner:
        def run(self, claim: object, run_config: RunConfig) -> Verdict:
            return Verdict(
                schema_version="1.0",
                claim_id="stub",
                verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
                reason_code=ReasonCode.IN_BAND,
                reported=0.9,
                measured_runs=[0.9],
                measured_agg=0.9,
                delta=0.0,
                tolerance_applied=None,
                commands_run=[],
                runs=[],
                env=EnvSnapshot(
                    image_digest="none",
                    python="3.11",
                    packages={},
                    commit="a" * 40,
                ),
                seed=42,
                traceback=None,
                judge_version=JUDGE_VERSION,
            )

    run_cfg = RunConfig(
        timeout_s=60,
        n_runs=1,
        cache_dir=str(tmp_path / "cache"),
        max_cpus=1.0,
        max_mem_mb=512,
        pids_limit=64,
        allowlist_hosts=[],
        offline_phase_b=True,
    )
    report = run_evaluation(
        CASES_DIR,
        runner=_FixedRunner(),  # type: ignore[arg-type]
        run_config=run_cfg,
        self_test=False,
        limit=2,
        output_dir=tmp_path / "eval_tokens",
        tokens_by_case={
            "case_01_valid_control_match": 1000,
            "case_02_valid_control_exact": 500,
        },
    )
    assert report.metrics.mean_cost_usd == NA
    assert report.metrics.total_tokens_used == 1500
    assert report.metrics.mean_tokens_used == pytest.approx(750.0)
    md = (tmp_path / "eval_tokens" / "eval_report.md").read_text(encoding="utf-8")
    assert "cost not configured" in md
    assert "1500 total (750.0000 mean / claim)" in md
