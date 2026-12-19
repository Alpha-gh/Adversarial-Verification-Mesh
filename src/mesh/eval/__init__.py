"""Evaluation harness package for seeded-error benchmarking."""

from mesh.eval.fixture_runner import SELF_TEST_DISCLAIMER, FixtureSelfTestRunner
from mesh.eval.harness import EvalReport, run_evaluation, write_eval_reports
from mesh.eval.loader import BenchmarkLoadError, load_benchmark_cases, resolve_case_claim
from mesh.eval.metrics import (
    NA,
    VERDICT_ORDER,
    CaseResult,
    EvalMetrics,
    Stage1Metrics,
    compute_eval_metrics,
    compute_stage1_precision_recall,
)

__all__ = [
    "NA",
    "SELF_TEST_DISCLAIMER",
    "VERDICT_ORDER",
    "BenchmarkLoadError",
    "CaseResult",
    "EvalMetrics",
    "EvalReport",
    "FixtureSelfTestRunner",
    "Stage1Metrics",
    "compute_eval_metrics",
    "compute_stage1_precision_recall",
    "load_benchmark_cases",
    "resolve_case_claim",
    "run_evaluation",
    "write_eval_reports",
]
