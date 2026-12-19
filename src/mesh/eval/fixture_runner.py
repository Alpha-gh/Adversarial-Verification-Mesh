"""Fixture-backed self-test runner keyed by case_id (NOT an accuracy measurement)."""

from __future__ import annotations

import platform
from dataclasses import dataclass

from mesh.contracts import (
    Claim,
    EnvSnapshot,
    ReasonCode,
    RunRecord,
    Verdict,
    VerdictKind,
)

SELF_TEST_DISCLAIMER = (
    "HARNESS SELF-TEST ONLY: verdicts come from a fixture table keyed by case_id. "
    "These numbers verify the evaluation harness wiring and are NOT a real accuracy measurement."
)


@dataclass(frozen=True)
class _FixtureOutcome:
    verdict: VerdictKind
    reason_code: ReasonCode
    measured_runs: list[float]
    measured_agg: float | None
    delta: float | None
    wall_s: float
    cost_usd: float
    traceback: str | None = None


_FIXTURE_OUTCOMES: dict[str, _FixtureOutcome] = {
    "case_01_valid_control_match": _FixtureOutcome(
        verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
        reason_code=ReasonCode.IN_BAND,
        measured_runs=[0.884],
        measured_agg=0.884,
        delta=-0.001,
        wall_s=12.4,
        cost_usd=0.01,
    ),
    "case_02_valid_control_exact": _FixtureOutcome(
        verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
        reason_code=ReasonCode.EXACT,
        measured_runs=[0.991],
        measured_agg=0.991,
        delta=0.0,
        wall_s=8.2,
        cost_usd=0.01,
    ),
    "case_03_seeded_mismatch": _FixtureOutcome(
        verdict=VerdictKind.MISMATCH,
        reason_code=ReasonCode.OUTSIDE_BAND,
        measured_runs=[0.864, 0.865, 0.863],
        measured_agg=0.864,
        delta=-0.048,
        wall_s=24.0,
        cost_usd=0.02,
    ),
    "case_04_seeded_build_failed_import": _FixtureOutcome(
        verdict=VerdictKind.BUILD_FAILED,
        reason_code=ReasonCode.IMPORT_ERROR,
        measured_runs=[],
        measured_agg=None,
        delta=None,
        wall_s=3.5,
        cost_usd=0.005,
        traceback="ModuleNotFoundError: No module named 'timm'",
    ),
    "case_05_seeded_build_failed_flag": _FixtureOutcome(
        verdict=VerdictKind.BUILD_FAILED,
        reason_code=ReasonCode.MISSING_FLAG,
        measured_runs=[],
        measured_agg=None,
        delta=None,
        wall_s=2.8,
        cost_usd=0.005,
        traceback="eval.py: error: unrecognized arguments: --old-flag",
    ),
    "case_06_seeded_unverifiable_timeout": _FixtureOutcome(
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=ReasonCode.TIMEOUT,
        measured_runs=[],
        measured_agg=None,
        delta=None,
        wall_s=60.0,
        cost_usd=0.01,
    ),
}


class FixtureSelfTestRunner:
    """Returns canned Verdict objects keyed by case_id for harness self-testing."""

    def __init__(self, outcomes: dict[str, _FixtureOutcome] | None = None) -> None:
        self._outcomes = outcomes if outcomes is not None else _FIXTURE_OUTCOMES

    def run_case(self, case_id: str, claim: Claim) -> tuple[Verdict, float, float]:
        """Return (verdict, wall_s, cost_usd) for the given case_id."""
        outcome = self._outcomes.get(case_id)
        if outcome is None:
            msg = f"No fixture self-test outcome registered for case_id {case_id!r}."
            raise KeyError(msg)

        runs = [
            RunRecord(
                exit_code=0
                if outcome.verdict
                in {
                    VerdictKind.MATCH_WITHIN_TOLERANCE,
                    VerdictKind.MISMATCH,
                }
                else 1,
                wall_s=outcome.wall_s,
                peak_mem_mb=256.0,
                log_uri=f"fixture://{case_id}/stdout.txt",
            )
        ]
        verdict = Verdict(
            schema_version="1.0",
            claim_id=claim.claim_id,
            verdict=outcome.verdict,
            reason_code=outcome.reason_code,
            reported=claim.reported,
            measured_runs=list(outcome.measured_runs),
            measured_agg=outcome.measured_agg,
            delta=outcome.delta,
            tolerance_applied=claim.tolerance,
            commands_run=[list(claim.entry.argv)],
            runs=runs,
            env=EnvSnapshot(
                image_digest="fixture-self-test",
                python=platform.python_version(),
                packages={},
                commit="fixture",
            ),
            seed=claim.entry.seed,
            traceback=outcome.traceback,
            judge_version="0.1.0-self-test",
        )
        return verdict, outcome.wall_s, outcome.cost_usd
