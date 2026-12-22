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
