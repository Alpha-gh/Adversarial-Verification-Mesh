"""Integration tests for the deterministic Stage 3 reporter, rules, tone lint, and goldens."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from mesh.contracts import ClaimsFile, ReasonCode, Reporter, VerdictKind, VerdictsFile
from mesh.orchestrator import MeshSettings, Orchestrator
from mesh.reporter import (
    MeshReporter,
    evaluate_hypotheses,
    extract_claim_sections,
    find_banned_words,
    format_github_issue_draft,
    lint_reporter_assets,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"
GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
VALID_PDF = FIXTURES_DIR / "sample_arxiv_paper.pdf"


def _load_fixtures() -> tuple[ClaimsFile, VerdictsFile]:
    claims = ClaimsFile.model_validate_json(
        (FIXTURES_DIR / "claims.json").read_text(encoding="utf-8")
    )
    verdicts = VerdictsFile.model_validate_json(
        (FIXTURES_DIR / "verdicts.json").read_text(encoding="utf-8")
    )
    return claims, verdicts


def test_mesh_reporter_conforms_to_protocol() -> None:
    assert isinstance(MeshReporter(), Reporter)


def test_tone_lint_passes_on_all_templates_and_rules() -> None:
    violations = lint_reporter_assets()
    assert violations == [], f"Tone lint violations found: {violations}"


def test_tone_lint_fails_when_banned_word_is_present(tmp_path: Path) -> None:
    bad_template = tmp_path / "bad.md.j2"
    bad_template.write_text("# Report\nThis number looks fake.\n", encoding="utf-8")

    violations = lint_reporter_assets(templates_dir=tmp_path)
    assert len(violations) == 1
    assert "bad.md.j2" in violations[0]
    assert "fake" in violations[0]


def test_rule_engine_signatures() -> None:
    claims, verdicts = _load_fixtures()
    by_kind = {v.verdict: v for v in verdicts.verdicts}

    # IMPORT_ERROR suggests an undeclared dependency and notes overlay pins are not applied yet.
    import_rules = evaluate_hypotheses(by_kind[VerdictKind.BUILD_FAILED])
    assert any("undeclared dependency" in r.hypothesis.lower() for r in import_rules)
    assert any(
        "requirements file" in r.next_step.lower() and "not applied yet" in r.next_step.lower()
        for r in import_rules
    )

    # DEP_INSTALL_FAILED and RUNTIME_ERROR also avoid promising overlay pins are applied.
    for reason in (ReasonCode.DEP_INSTALL_FAILED, ReasonCode.RUNTIME_ERROR):
        verdict = by_kind[VerdictKind.BUILD_FAILED].model_copy(update={"reason_code": reason})
        rules = evaluate_hypotheses(verdict)
        assert any(
            "requirements file" in r.next_step.lower() and "not applied yet" in r.next_step.lower()
            for r in rules
        )

    # MISSING_FLAG suggests an outdated documented command.
    missing_flag = by_kind[VerdictKind.BUILD_FAILED].model_copy(
        update={"reason_code": ReasonCode.MISSING_FLAG}
    )
    flag_rules = evaluate_hypotheses(missing_flag)
    assert any("outdated" in r.hypothesis.lower() for r in flag_rules)

    # TIMEOUT suggests reduced budget or subset run, and states not a penalty.
    timeout_v = by_kind[VerdictKind.UNVERIFIABLE_NO_ARTIFACTS].model_copy(
        update={"reason_code": ReasonCode.TIMEOUT}
    )
    timeout_rules = evaluate_hypotheses(timeout_v)
    assert any("subset" in r.hypothesis.lower() for r in timeout_rules)
    assert any("not a penalty" in r.next_step.lower() for r in timeout_rules)

    # Small delta + non-deterministic run triggers seed/hardware drift rule.
    nondet_claim = claims.claims[0].model_copy(
        update={"entry": claims.claims[0].entry.model_copy(update={"deterministic": False})}
    )
    small_mismatch = by_kind[VerdictKind.MISMATCH].model_copy(update={"delta": -0.008})
    nondet_rules = evaluate_hypotheses(small_mismatch, nondet_claim)
    assert any(r.rule_id == "mismatch_small_delta_nondet" for r in nondet_rules)
    assert any("seed variance" in r.hypothesis.lower() for r in nondet_rules)


def test_github_issue_draft_formatter_offline_and_constructive() -> None:
    claims, verdicts = _load_fixtures()
    draft = format_github_issue_draft(
        claims,
        verdicts,
        source_line=(
            "Source: arXiv URL https://arxiv.org/abs/2401.01234v2, identified as arXiv 2401.01234v2"
        ),
    )

    assert "DRAFT ONLY" in draft
    assert "not auto-posted" in draft
    assert "Reproducibility Diff:" in draft
    assert "Source**:" in draft
    assert find_banned_words(draft) == []


@pytest.mark.parametrize(
    ("kind", "golden_name"),
    [
        (VerdictKind.MATCH_WITHIN_TOLERANCE, "match_within_tolerance.md"),
        (VerdictKind.MISMATCH, "mismatch.md"),
        (VerdictKind.BUILD_FAILED, "build_failed.md"),
        (VerdictKind.UNVERIFIABLE_NO_ARTIFACTS, "unverifiable_no_artifacts.md"),
    ],
)
def test_golden_report_per_verdict(kind: VerdictKind, golden_name: str) -> None:
    claims, verdicts = _load_fixtures()
    selected = [v for v in verdicts.verdicts if v.verdict == kind]
    single_file = verdicts.model_copy(update={"verdicts": selected})

    reporter = MeshReporter()
    rendered_first = reporter.render(claims, single_file)
    rendered_second = reporter.render(claims, single_file)
    # Deterministic output (no timestamps or drift).
    assert rendered_first == rendered_second
    assert "2026-12-19T12:00:00Z" not in rendered_first["report.md"]
    assert find_banned_words(rendered_first["report.md"]) == []
    assert find_banned_words(rendered_first["report.html"]) == []

    golden_path = GOLDEN_DIR / golden_name
    if os.environ.get("MESH_UPDATE_GOLDENS") == "1":
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        golden_path.write_text(rendered_first["report.md"], encoding="utf-8")

    assert golden_path.is_file(), (
        f"Missing golden file {golden_path}. Run with MESH_UPDATE_GOLDENS=1 to generate."
    )
    assert rendered_first["report.md"] == golden_path.read_text(encoding="utf-8")


def test_pdf_and_url_jobs_render_identical_claim_sections(tmp_path: Path) -> None:
    settings_url = MeshSettings(runs_dir=tmp_path / "url", db_path=tmp_path / "url" / "mesh.db")
    orch_url = Orchestrator(settings_url)
    url_job = orch_url.create_job("https://arxiv.org/abs/2401.01234v2")
    orch_url.extract_job(url_job.job_id)
    orch_url.approve_job(url_job.job_id, approved_by="test")
    orch_url.run_job(url_job.job_id, execute=True)
    orch_url.report_job(url_job.job_id)

    settings_pdf = MeshSettings(runs_dir=tmp_path / "pdf", db_path=tmp_path / "pdf" / "mesh.db")
    orch_pdf = Orchestrator(settings_pdf)
    pdf_job, _ = orch_pdf.create_job_from_pdf(VALID_PDF)
    orch_pdf.extract_job(pdf_job.job_id)
    orch_pdf.approve_job(pdf_job.job_id, approved_by="test")
    orch_pdf.run_job(pdf_job.job_id, execute=True)
    orch_pdf.report_job(pdf_job.job_id)

    url_md = url_job.artifacts.report_md_path.read_text(encoding="utf-8")
    pdf_md = pdf_job.artifacts.report_md_path.read_text(encoding="utf-8")
    pdf_html = pdf_job.artifacts.report_html_path.read_text(encoding="utf-8")

    short_sha = hashlib.sha256(VALID_PDF.read_bytes()).hexdigest()[:12]
    assert (
        f"Source**: uploaded PDF (sha256 {short_sha}...), identified as arXiv 2401.01234v2"
        in pdf_md
    )
    assert (
        "Source**: arXiv URL https://arxiv.org/abs/2401.01234v2, identified as arXiv 2401.01234v2"
        in url_md
    )
    # Never print local file path or uploaded filename in the report header.
    assert str(VALID_PDF) not in pdf_md
    assert VALID_PDF.name not in pdf_md
    assert str(VALID_PDF) not in pdf_html
    assert VALID_PDF.name not in pdf_html

    # Claim sections are byte-for-byte identical regardless of how the job started.
    assert extract_claim_sections(pdf_md) == extract_claim_sections(url_md)
    assert find_banned_words(pdf_md) == []
    assert find_banned_words(url_md) == []


def test_reporter_renders_unmeasured_peak_memory_as_not_recorded() -> None:
    claims_file, verdicts_file = _load_fixtures()
    target = verdicts_file.verdicts[0]
    assert target.runs
    zero_mem_run = target.runs[0].model_copy(update={"peak_mem_mb": 0.0})
    updated_verdict = target.model_copy(update={"runs": [zero_mem_run]})
    updated_vf = verdicts_file.model_copy(update={"verdicts": [updated_verdict]})

    reporter = MeshReporter()
    rendered = reporter.render(claims_file, updated_vf)
    assert "peak_mem=not recorded" in rendered["report.md"]
    assert "peak_mem=0.0MB" not in rendered["report.md"]
