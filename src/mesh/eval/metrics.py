"""Deterministic evaluation metrics with zero-denominator 'n/a' guarantees."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from mesh.contracts import BenchmarkCategory, Claim, VerdictKind

NA: Literal["n/a"] = "n/a"
RatioValue = float | Literal["n/a"]

VERDICT_ORDER: tuple[VerdictKind, ...] = (
    VerdictKind.MATCH_WITHIN_TOLERANCE,
    VerdictKind.MISMATCH,
    VerdictKind.BUILD_FAILED,
    VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
)


def _safe_ratio(numerator: int, denominator: int) -> RatioValue:
    if denominator <= 0:
        return NA
    return numerator / denominator


def _safe_mean(values: list[float]) -> RatioValue:
    if not values:
        return NA
    return sum(values) / len(values)


@dataclass(frozen=True)
class CaseResult:
    """Comparison outcome for a single BenchmarkCase."""

    case_id: str
    category: str
    expected_verdict: str
    expected_reason_code: str
    actual_verdict: str | None
    actual_reason_code: str | None
    verdict_match: bool
    reason_match: bool
    infra_failed: bool
    wall_s: float | None
    cost_usd: float | None
    tokens_used: int | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Stage1Metrics:
    """Optional Stage 1 extraction precision/recall matched on (table cell, metric)."""

    matched: int
    gold_total: int
    extracted_total: int
    precision: RatioValue
    recall: RatioValue

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EvalMetrics:
    """Aggregated benchmark metrics across a set of CaseResult entries."""

    true_mismatch_recall: RatioValue
    false_alarm_rate: RatioValue
    build_recovery_rate: RatioValue
    mean_cost_usd: RatioValue
    mean_wall_s: RatioValue
    confusion_matrix: dict[str, dict[str, int]]
    counts: dict[str, int]
    total_tokens_used: int = 0
    mean_tokens_used: RatioValue = NA
    stage1: Stage1Metrics | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["stage1"] = self.stage1.to_dict() if self.stage1 is not None else None
        return data


def _claim_key(claim: Claim) -> tuple[str, str, str, str]:
    ref = claim.paper_ref
    return (
        ref.table.strip().lower(),
        ref.row_label.strip().lower(),
        ref.column_label.strip().lower(),
        claim.metric.strip().lower(),
    )


def compute_stage1_precision_recall(
    extracted_claims: list[Claim],
    gold_claims: list[Claim],
) -> Stage1Metrics:
    """Compute Stage 1 precision and recall matched on (table cell, metric)."""
    extracted_keys = {_claim_key(c) for c in extracted_claims}
    gold_keys = {_claim_key(c) for c in gold_claims}
    matched = len(extracted_keys & gold_keys)
    return Stage1Metrics(
        matched=matched,
        gold_total=len(gold_keys),
        extracted_total=len(extracted_keys),
        precision=_safe_ratio(matched, len(extracted_keys)),
        recall=_safe_ratio(matched, len(gold_keys)),
    )


def compute_eval_metrics(
    results: list[CaseResult],
    *,
    stage1: Stage1Metrics | None = None,
) -> EvalMetrics:
    """Compute benchmark metrics, returning 'n/a' whenever a denominator is zero."""
    matrix: dict[str, dict[str, int]] = {
        expected.value: {actual.value: 0 for actual in VERDICT_ORDER} for expected in VERDICT_ORDER
    }

    expected_mismatch_total = 0
    expected_mismatch_hit = 0
    valid_control_total = 0
    valid_control_false_alarm = 0
    attempted_total = len(results)
    clean_executed = 0

    wall_values: list[float] = []
    cost_values: list[float] = []
    token_values: list[int] = []

    for res in results:
        if res.expected_verdict == VerdictKind.MISMATCH.value:
            expected_mismatch_total += 1
            if res.actual_verdict == VerdictKind.MISMATCH.value:
                expected_mismatch_hit += 1

        if res.category == BenchmarkCategory.VALID_CONTROL.value:
            valid_control_total += 1
            if res.actual_verdict == VerdictKind.MISMATCH.value:
                valid_control_false_alarm += 1

        if (not res.infra_failed) and (res.actual_verdict != VerdictKind.BUILD_FAILED.value):
            clean_executed += 1

        if res.wall_s is not None:
            wall_values.append(res.wall_s)
        if res.cost_usd is not None:
            cost_values.append(res.cost_usd)
        if res.tokens_used is not None:
            token_values.append(res.tokens_used)

        if res.expected_verdict in matrix and res.actual_verdict in matrix[res.expected_verdict]:
            matrix[res.expected_verdict][res.actual_verdict] += 1

    return EvalMetrics(
        true_mismatch_recall=_safe_ratio(expected_mismatch_hit, expected_mismatch_total),
        false_alarm_rate=_safe_ratio(valid_control_false_alarm, valid_control_total),
        build_recovery_rate=_safe_ratio(clean_executed, attempted_total),
        mean_cost_usd=_safe_mean(cost_values),
        mean_wall_s=_safe_mean(wall_values),
        confusion_matrix=matrix,
        counts={
            "expected_mismatch_hit": expected_mismatch_hit,
            "expected_mismatch_total": expected_mismatch_total,
            "valid_control_false_alarm": valid_control_false_alarm,
            "valid_control_total": valid_control_total,
            "clean_executed": clean_executed,
            "attempted_total": attempted_total,
        },
        total_tokens_used=sum(token_values),
        mean_tokens_used=_safe_mean([float(v) for v in token_values]),
        stage1=stage1,
    )
