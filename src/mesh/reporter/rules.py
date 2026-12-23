"""Data-driven likely-cause hypothesis rule engine (deterministic, no LLM)."""

from __future__ import annotations

from dataclasses import dataclass

from mesh.contracts import Claim, ReasonCode, Verdict, VerdictKind

SMALL_DELTA_THRESHOLD = 0.02


@dataclass(frozen=True)
class HypothesisRule:
    """Single signature mapping a verdict/reason pattern to a constructive hypothesis."""

    rule_id: str
    verdict: VerdictKind
    reason_code: ReasonCode | None
    hypothesis: str
    next_step: str
    match_small_delta_nondet: bool = False


SIGNATURE_RULES: tuple[HypothesisRule, ...] = (
    HypothesisRule(
        rule_id="match_in_band",
        verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
        reason_code=ReasonCode.IN_BAND,
        hypothesis=(
            "The measured value fell within the configured tolerance band, which is consistent "
            "with the reported table entry."
        ),
        next_step="No follow-up action is needed for this claim.",
    ),
    HypothesisRule(
        rule_id="match_exact",
        verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
        reason_code=ReasonCode.EXACT,
        hypothesis=(
            "The measured value rounded to the reported table resolution equals the reported entry."
        ),
        next_step="No follow-up action is needed for this claim.",
    ),
    HypothesisRule(
        rule_id="mismatch_small_delta_nondet",
        verdict=VerdictKind.MISMATCH,
        reason_code=ReasonCode.OUTSIDE_BAND,
        match_small_delta_nondet=True,
        hypothesis=(
            "One possible explanation is run-to-run seed variance or hardware/floating-point "
            "drift, since the delta is small and the command is not marked deterministic."
        ),
        next_step=(
            "Consider re-running with a pinned random seed, deterministic backend flags, "
            "or a wider multi-run sample to characterize variance."
        ),
    ),
    HypothesisRule(
        rule_id="mismatch_outside_band",
        verdict=VerdictKind.MISMATCH,
        reason_code=ReasonCode.OUTSIDE_BAND,
        hypothesis=(
            "This gap may stem from differences in checkpoint selection, preprocessing steps, "
            "evaluation split configuration, or library versions relative to the paper setup."
        ),
        next_step=(
            "One helpful check is to compare the pinned commit, package versions, and exact "
            "evaluation flags against the paper's appendix or README instructions."
        ),
    ),
    HypothesisRule(
        rule_id="build_import_error",
        verdict=VerdictKind.BUILD_FAILED,
        reason_code=ReasonCode.IMPORT_ERROR,
        hypothesis=(
            "An undeclared dependency or optional package extra may be missing from the "
            "repository's dependency specification."
        ),
        next_step=(
            "Consider checking the traceback for the missing module name. The authors could add "
            "the dependency to the repository's requirements file; overlay dependency pins are "
            "recorded only and are not applied yet."
        ),
    ),
    HypothesisRule(
        rule_id="build_missing_flag",
        verdict=VerdictKind.BUILD_FAILED,
        reason_code=ReasonCode.MISSING_FLAG,
        hypothesis=(
            "The documented command or CLI flag name may be outdated relative to the pinned "
            "commit in the repository."
        ),
        next_step=(
            "Consider inspecting the script's `--help` output at this commit and submitting "
            "an updated command overlay."
        ),
    ),
    HypothesisRule(
        rule_id="build_dep_install_failed",
        verdict=VerdictKind.BUILD_FAILED,
        reason_code=ReasonCode.DEP_INSTALL_FAILED,
        hypothesis=(
            "Dependency version drift or platform wheel incompatibility may have prevented the "
            "environment from resolving cleanly."
        ),
        next_step=(
            "One possible option is for the authors to update the repository's requirements file "
            "or specify a compatible Python/base-image version; overlay dependency pins are "
            "recorded only and are not applied yet."
        ),
    ),
    HypothesisRule(
        rule_id="build_entrypoint_not_found",
        verdict=VerdictKind.BUILD_FAILED,
        reason_code=ReasonCode.ENTRYPOINT_NOT_FOUND,
        hypothesis=(
            "The referenced script path or module entrypoint may have been moved or renamed at "
            "this commit."
        ),
        next_step=(
            "Consider checking the repository file tree at the pinned SHA to locate the current "
            "evaluation entrypoint."
        ),
    ),
    HypothesisRule(
        rule_id="build_runtime_error",
        verdict=VerdictKind.BUILD_FAILED,
        reason_code=ReasonCode.RUNTIME_ERROR,
        hypothesis=(
            "A runtime configuration mismatch, upstream library API change, or missing local "
            "input file may have interrupted execution."
        ),
        next_step=(
            "Review the captured traceback and package snapshot below to consider whether a "
            "runtime flag or an update to the repository's requirements file may help; overlay "
            "dependency pins are recorded only and are not applied yet."
        ),
    ),
    HypothesisRule(
        rule_id="unverifiable_timeout",
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=ReasonCode.TIMEOUT,
        hypothesis=(
            "Execution exceeded the configured time budget; a reduced budget target or smaller "
            "evaluation subset run may allow completion within sandbox limits."
        ),
        next_step=(
            "This claim is skipped and is not a penalty. Consider retrying with a higher timeout "
            "or a documented fast-eval subset flag."
        ),
    ),
    HypothesisRule(
        rule_id="unverifiable_no_repo",
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=ReasonCode.NO_REPO,
        hypothesis=(
            "No public repository link was identified for this item, so automated execution "
            "could not be attempted."
        ),
        next_step=(
            "This claim is skipped and is not a penalty. If a public repository is available, "
            "supplying its URL enables verification."
        ),
    ),
    HypothesisRule(
        rule_id="unverifiable_private_data",
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=ReasonCode.PRIVATE_DATA,
        hypothesis=(
            "The required dataset or checkpoint may be private, gated, or unavailable without "
            "credentials."
        ),
        next_step=(
            "This claim is skipped and is not a penalty. Public release mirrors or a small "
            "synthetic fixture would allow future verification."
        ),
    ),
    HypothesisRule(
        rule_id="unverifiable_gpu_required",
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=ReasonCode.GPU_REQUIRED,
        hypothesis=(
            "This evaluation may require GPU acceleration that is not available in the current "
            "CPU-first sandbox profile."
        ),
        next_step=(
            "This claim is skipped and is not a penalty. Re-running on a GPU-enabled runner or "
            "providing a CPU evaluation path may resolve this."
        ),
    ),
    HypothesisRule(
        rule_id="unverifiable_oom",
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=ReasonCode.OOM,
        hypothesis=(
            "The run may have exceeded the sandbox memory cap; reducing batch size or running a "
            "smaller evaluation subset could keep peak memory within limits."
        ),
        next_step=(
            "This claim is skipped and is not a penalty. Consider retrying with a larger memory "
            "limit or a lower-memory evaluation flag."
        ),
    ),
    HypothesisRule(
        rule_id="unverifiable_metric_not_found",
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=ReasonCode.METRIC_NOT_FOUND,
        hypothesis=(
            "The script finished, though the configured output parser did not match the target "
            "metric in stdout/stderr; the parser pattern may need adjustment."
        ),
        next_step=(
            "This claim is skipped and is not a penalty. Inspect the recorded run log to update "
            "the output extraction pattern."
        ),
    ),
)


def _is_small_delta_nondet(verdict: Verdict, claim: Claim | None) -> bool:
    if verdict.delta is None or claim is None:
        return False
    return (not claim.entry.deterministic) and (abs(verdict.delta) <= SMALL_DELTA_THRESHOLD)


def evaluate_hypotheses(verdict: Verdict, claim: Claim | None = None) -> list[HypothesisRule]:
    """Return matching hypothesis rules in deterministic order."""
    small_nondet = _is_small_delta_nondet(verdict, claim)
    matches: list[HypothesisRule] = []
    for rule in SIGNATURE_RULES:
        if rule.verdict != verdict.verdict:
            continue
        if rule.reason_code is not None and rule.reason_code != verdict.reason_code:
            continue
        if rule.match_small_delta_nondet and not small_nondet:
            continue
        matches.append(rule)
    return matches


def all_rule_texts() -> list[tuple[str, str]]:
    """Return (label, text) pairs for every rule hypothesis and next step."""
    items: list[tuple[str, str]] = []
    for rule in SIGNATURE_RULES:
        items.append((f"rule:{rule.rule_id}.hypothesis", rule.hypothesis))
        items.append((f"rule:{rule.rule_id}.next_step", rule.next_step))
    return items
