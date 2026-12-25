"""Benchmark evaluation harness and JSON/Markdown report generation."""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mesh.contracts import Claim, ClaimRunner, RepoRef, RunConfig
from mesh.eval.fixture_runner import SELF_TEST_DISCLAIMER, FixtureSelfTestRunner
from mesh.eval.loader import load_benchmark_cases, resolve_case_claim
from mesh.eval.metrics import (
    VERDICT_ORDER,
    CaseResult,
    EvalMetrics,
    RatioValue,
    compute_eval_metrics,
    compute_stage1_precision_recall,
)

_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def _resolve_local_repo_ref(raw_repo: str, *, repo_root: Path | None) -> RepoRef | None:
    """Resolve a git HEAD commit SHA only when case.repo points to a local directory."""
    if "://" in raw_repo:
        return None
    candidate = Path(raw_repo)
    if not candidate.is_absolute():
        base = repo_root if repo_root is not None else Path.cwd()
        candidate = base / candidate
    if not candidate.is_dir():
        return None

    resolved = candidate.resolve()
    proc = subprocess.run(
        ["git", "-C", str(resolved), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15.0,
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or "not a git repository"
        msg = f"Local benchmark repo {resolved} has no git commit (HEAD): {detail}"
        raise RuntimeError(msg)

    sha = proc.stdout.strip()
    if not _SHA_RE.fullmatch(sha):
        msg = f"Local benchmark repo {resolved} returned invalid git HEAD SHA: {sha!r}"
        raise RuntimeError(msg)
    return RepoRef(url=str(resolved), commit=sha.lower())


def _fmt_ratio(value: RatioValue, *, as_percent: bool = False) -> str:
    if value == "n/a":
        return "n/a"
    if as_percent:
        return f"{value * 100.0:.1f}%"
    return f"{value:.4f}"


@dataclass(frozen=True)
class EvalReport:
    """Complete evaluation report object serializable to JSON and Markdown."""

    mode: str
    disclaimer: str | None
    metrics: EvalMetrics
    cases: list[CaseResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "disclaimer": self.disclaimer,
            "metrics": self.metrics.to_dict(),
            "cases": [case.to_dict() for case in self.cases],
        }

    def to_markdown(self) -> str:
        lines: list[str] = ["# Evaluation Report", ""]
        if self.disclaimer:
            lines.append(f"> **{self.disclaimer}**")
            lines.append("")

        m = self.metrics
        if m.mean_cost_usd == "n/a":
            cost_value = "cost not configured"
            if m.mean_tokens_used != "n/a":
                cost_detail = (
                    f"tokens used: {m.total_tokens_used} total "
                    f"({_fmt_ratio(m.mean_tokens_used)} mean / claim)"
                )
            else:
                cost_detail = "tokens not recorded"
        else:
            cost_value = _fmt_ratio(m.mean_cost_usd)
            cost_detail = "averaged over reported costs"

        lines.extend(
            [
                f"- **Mode**: `{self.mode}`",
                f"- **Cases attempted**: {m.counts['attempted_total']}",
                "",
                "## Headline Metrics",
                "",
                "| Metric | Value | Detail |",
                "| --- | --- | --- |",
                (
                    f"| True Mismatch Recall "
                    f"| {_fmt_ratio(m.true_mismatch_recall, as_percent=True)} "
                    f"| {m.counts['expected_mismatch_hit']}/{m.counts['expected_mismatch_total']} |"
                ),
                (
                    f"| False Alarm Rate | {_fmt_ratio(m.false_alarm_rate, as_percent=True)} "
                    f"| {m.counts['valid_control_false_alarm']}/{m.counts['valid_control_total']} |"
                ),
                (
                    f"| Build Recovery Rate | {_fmt_ratio(m.build_recovery_rate, as_percent=True)} "
                    f"| {m.counts['clean_executed']}/{m.counts['attempted_total']} |"
                ),
                f"| Mean Cost / Claim (USD) | {cost_value} | {cost_detail} |",
                (
                    f"| Mean Runtime / Claim (s) | {_fmt_ratio(m.mean_wall_s)} "
                    f"| averaged over reported wall times |"
                ),
                "",
            ]
        )

        if m.stage1 is not None:
            s1 = m.stage1
            lines.extend(
                [
                    "## Stage 1 Extraction Metrics",
                    "",
                    f"- **Matched**: {s1.matched}",
                    f"- **Precision**: {_fmt_ratio(s1.precision, as_percent=True)} "
                    f"({s1.matched}/{s1.extracted_total})",
                    f"- **Recall**: {_fmt_ratio(s1.recall, as_percent=True)} "
                    f"({s1.matched}/{s1.gold_total})",
                    "",
                ]
            )

        lines.extend(["## 4x4 Confusion Matrix (rows=expected, cols=actual)", ""])
        short_cols = [kind.value for kind in VERDICT_ORDER]
        lines.append("| Expected \\ Actual | " + " | ".join(short_cols) + " |")
        lines.append("| --- | " + " | ".join("---" for _ in short_cols) + " |")
        for expected in short_cols:
            row_vals = [str(m.confusion_matrix[expected][actual]) for actual in short_cols]
            lines.append(f"| {expected} | " + " | ".join(row_vals) + " |")

        lines.extend(
            [
                "",
                "## Per-Case Results",
                "",
                (
                    "| Case | Category | Expected | Actual | Reason Match "
                    "| Infra Failed | Wall (s) | Tokens | Cost (USD) |"
                ),
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for case in self.cases:
            wall_s = f"{case.wall_s:.2f}" if case.wall_s is not None else "n/a"
            tokens = str(case.tokens_used) if case.tokens_used is not None else "n/a"
            cost = f"{case.cost_usd:.4f}" if case.cost_usd is not None else "n/a"
            actual = (
                f"{case.actual_verdict} ({case.actual_reason_code})"
                if case.actual_verdict is not None
                else "INFRA_FAILED"
            )
            lines.append(
                f"| {case.case_id} | {case.category} | "
                f"{case.expected_verdict} ({case.expected_reason_code}) | {actual} | "
                f"{case.reason_match} | {case.infra_failed} | {wall_s} | {tokens} | {cost} |"
            )

        return "\n".join(lines).rstrip() + "\n"


def write_eval_reports(report: EvalReport, output_dir: Path) -> tuple[Path, Path]:
    """Write eval_report.json and eval_report.md to output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "eval_report.json"
    md_path = output_dir / "eval_report.md"
    json_path.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    md_path.write_text(report.to_markdown(), encoding="utf-8")
    return json_path, md_path


def run_evaluation(
    cases_dir: Path,
    *,
    runner: ClaimRunner | None = None,
    run_config: RunConfig | None = None,
    fixture_runner: FixtureSelfTestRunner | None = None,
    self_test: bool = False,
    limit: int | None = None,
    repo_root: Path | None = None,
    output_dir: Path | None = None,
    runs_dir: Path | None = None,
    extracted_claims: list[Claim] | None = None,
    gold_claims: list[Claim] | None = None,
    tokens_by_case: dict[str, int] | None = None,
) -> EvalReport:
    """Execute BenchmarkCases and compute evaluation metrics and reports."""
    cases = load_benchmark_cases(cases_dir, limit=limit)
    use_self_test = self_test or (runner is None and fixture_runner is not None)
    active_fixture = fixture_runner if fixture_runner is not None else FixtureSelfTestRunner()
    effective_runs_root = (
        runs_dir
        if runs_dir is not None
        else (output_dir if output_dir is not None else Path("runs"))
    )

    results: list[CaseResult] = []
    for case in cases:
        try:
            claim = resolve_case_claim(case, repo_root=repo_root)
            if use_self_test:
                verdict, wall_s, cost_usd = active_fixture.run_case(case.case_id, claim)
            else:
                if runner is None or run_config is None:
                    msg = "runner and run_config are required when self_test=False."
                    raise RuntimeError(msg)
                configure_fn = getattr(runner, "configure_job", None)
                if callable(configure_fn):
                    repo_ref = (
                        case.repo
                        if isinstance(case.repo, RepoRef)
                        else _resolve_local_repo_ref(case.repo, repo_root=repo_root)
                    )
                    if repo_ref is not None:
                        configure_fn(
                            repo_ref,
                            job_id=f"eval-{case.case_id}",
                            runs_root=effective_runs_root,
                        )
                started = time.monotonic()
                verdict = runner.run(claim, run_config)
                wall_s = (
                    sum(r.wall_s for r in verdict.runs)
                    if verdict.runs
                    else time.monotonic() - started
                )
                cost_usd = None

            tokens_used = tokens_by_case.get(case.case_id) if tokens_by_case is not None else None
            results.append(
                CaseResult(
                    case_id=case.case_id,
                    category=case.category.value,
                    expected_verdict=case.expected_verdict.value,
                    expected_reason_code=case.expected_reason_code.value,
                    actual_verdict=verdict.verdict.value,
                    actual_reason_code=verdict.reason_code.value,
                    verdict_match=verdict.verdict == case.expected_verdict,
                    reason_match=verdict.reason_code == case.expected_reason_code,
                    infra_failed=False,
                    wall_s=wall_s,
                    cost_usd=cost_usd,
                    tokens_used=tokens_used,
                )
            )
        except Exception as exc:
            results.append(
                CaseResult(
                    case_id=case.case_id,
                    category=case.category.value,
                    expected_verdict=case.expected_verdict.value,
                    expected_reason_code=case.expected_reason_code.value,
                    actual_verdict=None,
                    actual_reason_code=None,
                    verdict_match=False,
                    reason_match=False,
                    infra_failed=True,
                    wall_s=None,
                    cost_usd=None,
                    tokens_used=None,
                    detail=str(exc),
                )
            )

    stage1 = None
    if extracted_claims is not None and gold_claims is not None:
        stage1 = compute_stage1_precision_recall(extracted_claims, gold_claims)

    metrics = compute_eval_metrics(results, stage1=stage1)
    report = EvalReport(
        mode="fixture_self_test" if use_self_test else "registry_runner",
        disclaimer=SELF_TEST_DISCLAIMER if use_self_test else None,
        metrics=metrics,
        cases=results,
    )
    if output_dir is not None:
        write_eval_reports(report, output_dir)
    return report
