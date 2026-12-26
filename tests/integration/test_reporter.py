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


def test_unmeasured_claims_omit_na_pairs_and_keep_measured_for_match_and_mismatch() -> None:
    claims_file, verdicts_file = _load_fixtures()
    by_kind = {v.verdict: v for v in verdicts_file.verdicts}
    reporter = MeshReporter()

    # MATCH and MISMATCH keep the full Reported vs Measured vs Delta line.
    match_out = reporter.render(
        claims_file,
        verdicts_file.model_copy(
            update={"verdicts": [by_kind[VerdictKind.MATCH_WITHIN_TOLERANCE]]}
        ),
    )
    assert "**Reported vs Measured vs Delta**:" in match_out["report.md"]
    assert "<strong>Reported vs Measured vs Delta:</strong>" in match_out["report.html"]

    mismatch_out = reporter.render(
        claims_file, verdicts_file.model_copy(update={"verdicts": [by_kind[VerdictKind.MISMATCH]]})
    )
    assert "**Reported vs Measured vs Delta**:" in mismatch_out["report.md"]
    assert "<strong>Reported vs Measured vs Delta:</strong>" in mismatch_out["report.html"]

    # Every BUILD_FAILED and UNVERIFIABLE_* reason code uses "Reported: ... Not measured: ...".
    reason_cases: list[tuple[VerdictKind, ReasonCode, str]] = [
        (VerdictKind.BUILD_FAILED, ReasonCode.IMPORT_ERROR, "the run did not complete"),
        (VerdictKind.BUILD_FAILED, ReasonCode.DEP_INSTALL_FAILED, "dependency installation failed"),
        (VerdictKind.BUILD_FAILED, ReasonCode.MISSING_FLAG, "the command flag was not recognized"),
        (
            VerdictKind.BUILD_FAILED,
            ReasonCode.ENTRYPOINT_NOT_FOUND,
            "the entry script was not found",
        ),
        (VerdictKind.BUILD_FAILED, ReasonCode.RUNTIME_ERROR, "the run exited with an error"),
        (
            VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            ReasonCode.TIMEOUT,
            "the run exceeded the time limit",
        ),
        (
            VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            ReasonCode.NO_REPO,
            "no public repository was linked",
        ),
        (
            VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            ReasonCode.PRIVATE_DATA,
            "required data or checkpoint was unavailable",
        ),
        (VerdictKind.UNVERIFIABLE_NO_ARTIFACTS, ReasonCode.GPU_REQUIRED, "a GPU was required"),
        (
            VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            ReasonCode.OOM,
            "the run exceeded the memory limit",
        ),
        (
            VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            ReasonCode.METRIC_NOT_FOUND,
            "the metric was not found in output",
        ),
    ]
    for kind, reason, expected_phrase in reason_cases:
        base = by_kind[kind]
        verdict = base.model_copy(
            update={
                "reason_code": reason,
                "reported": 0.81,
                "measured_agg": None,
                "delta": None,
                "measured_runs": [],
            }
        )
        out = reporter.render(claims_file, verdicts_file.model_copy(update={"verdicts": [verdict]}))
        for fmt in ("report.md", "report.html"):
            assert "measured `n/a`" not in out[fmt]
            assert "delta `n/a`" not in out[fmt]
            assert "measured <code>n/a</code>" not in out[fmt]
            assert "delta <code>n/a</code>" not in out[fmt]
            assert "Reported vs Measured vs Delta" not in out[fmt]
            assert expected_phrase in out[fmt]
            assert reason.value in out[fmt]
        assert (
            f"- Reported: 0.8100 (fraction). Not measured: {expected_phrase} ({reason.value})."
            in out["report.md"]
        )
        assert find_banned_words(out["report.md"]) == []
        assert find_banned_words(out["report.html"]) == []

    # When measured exists without delta on an unmeasured verdict, print only Measured.
    partial_verdict = by_kind[VerdictKind.BUILD_FAILED].model_copy(
        update={"measured_agg": 0.5, "delta": None}
    )
    partial_out = reporter.render(
        claims_file, verdicts_file.model_copy(update={"verdicts": [partial_verdict]})
    )
    assert "Measured: 0.5000 (fraction)." in partial_out["report.md"]
    assert "Delta:" not in partial_out["report.md"]


def test_header_uses_paper_title_and_keeps_id_in_source() -> None:
    from mesh.reporter import inject_source_header

    claims_file, verdicts_file = _load_fixtures()
    reporter = MeshReporter()

    rendered = reporter.render(claims_file, verdicts_file)
    rendered = inject_source_header(
        rendered,
        "Source: arXiv URL https://arxiv.org/abs/2401.01234v2, identified as arXiv 2401.01234v2",
    )
    assert f"- **Paper**: {claims_file.paper.title}\n- **Source**: " in rendered["report.md"]
    assert "arXiv 2401.01234v2" in rendered["report.md"]
    assert (
        f'<p class="meta"><strong>Paper:</strong> {claims_file.paper.title}</p>'
        in (rendered["report.html"])
    )
    assert "arXiv 2401.01234v2" in rendered["report.html"]

    # Blank title falls back to arXiv:<id>.
    blank_claims = claims_file.model_copy(
        update={"paper": claims_file.paper.model_copy(update={"title": "   "})}
    )
    blank_rendered = reporter.render(blank_claims, verdicts_file)
    assert "- **Paper**: arXiv:2401.01234v2" in blank_rendered["report.md"]
    assert (
        '<p class="meta"><strong>Paper:</strong> arXiv:2401.01234v2</p>'
        in (blank_rendered["report.html"])
    )


def test_shared_hypotheses_grouped_once_for_three_failed_claims() -> None:
    claims_file, verdicts_file = _load_fixtures()
    base_failed = next(v for v in verdicts_file.verdicts if v.verdict == VerdictKind.BUILD_FAILED)
    failed_claims = [
        base_failed.model_copy(
            update={
                "claim_id": f"arxiv:1902.07153#tab1.r{i}.c1",
                "reported": val,
                "measured_agg": None,
                "delta": None,
            }
        )
        for i, val in enumerate((0.81, 0.719, 0.789), start=1)
    ]
    out = MeshReporter().render(
        claims_file, verdicts_file.model_copy(update={"verdicts": failed_claims})
    )
    shared_text = (
        "An undeclared dependency or optional package extra may be missing from the "
        "repository's dependency specification."
    )
    import html

    for fmt in ("report.md", "report.html"):
        text = out[fmt]
        comparable = html.unescape(text) if fmt == "report.html" else text
        assert "Likely causes (apply to all failed claims above)" in text
        assert "Likely-Cause Hypotheses" not in text
        assert comparable.count(shared_text) == 1
        assert "measured `n/a`" not in text
        assert "delta `n/a`" not in text
        assert find_banned_words(text) == []

    # Mixed subset: 2 IMPORT_ERROR + 1 TIMEOUT -> shared rule hoisted, TIMEOUT kept inline.
    base_unv = next(
        v for v in verdicts_file.verdicts if v.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    )
    timeout_claim = base_unv.model_copy(
        update={
            "claim_id": "arxiv:1902.07153#tab1.r4.c1",
            "reason_code": ReasonCode.TIMEOUT,
            "reported": 0.65,
            "measured_agg": None,
            "delta": None,
        }
    )
    mixed_out = MeshReporter().render(
        claims_file,
        verdicts_file.model_copy(update={"verdicts": [*failed_claims[:2], timeout_claim]}),
    )
    assert "### Shared likely causes (apply to multiple claims above)" in mixed_out["report.md"]
    assert mixed_out["report.md"].count(shared_text) == 1
    assert "#### Likely-Cause Hypotheses" in mixed_out["report.md"]
    assert mixed_out["report.md"].count("#### Likely-Cause Hypotheses") == 1
    assert "unverifiable_timeout" in mixed_out["report.md"]


def test_text_statements_side_file_absent_shows_reason_without_duplicating(tmp_path: Path) -> None:
    from mesh.reporter import TEXT_STATEMENTS_FILENAME, inject_text_statements_from_file

    claims_file, verdicts_file = _load_fixtures()
    base = MeshReporter().render(claims_file, verdicts_file)
    missing = tmp_path / TEXT_STATEMENTS_FILENAME
    after = inject_text_statements_from_file(base, missing)
    for fmt in ("report.md", "report.html"):
        assert after[fmt].count("What the paper claims (stated in text, not checked)") == 1
        assert "No statements were extracted (language model not enabled)." in after[fmt]
        assert "Statements: none (language model not enabled)" in after[fmt]
        assert (
            "Mesh checks table values against code and does not evaluate these sentences."
            in after[fmt]
        )


def test_text_statements_section_renders_and_escapes_script(tmp_path: Path) -> None:
    import json

    from mesh.reporter import TEXT_STATEMENTS_FILENAME, inject_text_statements_from_file

    claims_file, verdicts_file = _load_fixtures()
    base = MeshReporter().render(claims_file, verdicts_file)
    side_file = tmp_path / TEXT_STATEMENTS_FILENAME
    side_file.write_text(
        json.dumps(
            {
                "note": "statements found by pattern scan (language model unavailable)",
                "statements": [
                    {
                        "quote": "Our method improves accuracy to 88.2% <script>alert(1)</script>.",
                        "page": 3,
                        "kind": "result",
                    },
                    {
                        "quote": "Speedup of 2.5x\x00\x07 " + ("x" * 400),
                        "page": None,
                        "kind": "comparison",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    out = inject_text_statements_from_file(base, side_file)
    for fmt in ("report.md", "report.html"):
        text = out[fmt]
        assert "What the paper claims (stated in text, not checked)" in text
        assert "statements found by pattern scan (language model unavailable)" in text
        assert (
            "Mesh checks table values against code and does not evaluate these sentences." in text
        )
        assert "<script>alert(1)</script>" not in text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text
        assert "(page 3, result)" in text
        assert "(comparison)" in text
        assert "\x00" not in text
        assert "\x07" not in text
        assert find_banned_words(text) == []

    # Defensive 300-char cap applied even when the side file holds longer text.
    speedup_line = next(line for line in out["report.md"].splitlines() if "Speedup of 2.5x" in line)
    assert len(speedup_line) <= 340

    # Empty statements list with model failure reason renders explicit reason and diagnostic.
    empty_side = tmp_path / "empty_text_statements.json"
    empty_side.write_text(
        json.dumps(
            {
                "statements": [],
                "empty_reason": "model call failed",
                "diagnostic": "Statements: pattern scan (language model unavailable)",
            }
        ),
        encoding="utf-8",
    )
    empty_out = inject_text_statements_from_file(base, empty_side)
    for fmt in ("report.md", "report.html"):
        assert empty_out[fmt].count("What the paper claims (stated in text, not checked)") == 1
        assert "No statements were extracted (model call failed)." in empty_out[fmt]
        assert "Statements: pattern scan (language model unavailable)" in empty_out[fmt]
        assert (
            "Mesh checks table values against code and does not evaluate these sentences."
            in empty_out[fmt]
        )

    # Proposed/verified/dropped diagnostic line rendered accurately.
    diag_side = tmp_path / "diag_text_statements.json"
    diag_side.write_text(
        json.dumps(
            {
                "statements": [
                    {"quote": "We achieve 81.4% accuracy.", "page": 1, "kind": "result"}
                ],
                "proposed_count": 9,
                "verified_count": 6,
                "dropped_count": 3,
            }
        ),
        encoding="utf-8",
    )
    diag_out = inject_text_statements_from_file(base, diag_side)
    for fmt in ("report.md", "report.html"):
        assert (
            "Statements: model call used; 9 proposed, 6 verified "
            "(3 dropped: quote not found in text)" in diag_out[fmt]
        )


def test_zero_values_no_repo_next_step_wording() -> None:
    from mesh.contracts import ReasonCode, SkippedItem

    claims_file, verdicts_file = _load_fixtures()
    no_table_claims = claims_file.model_copy(
        update={
            "repo": None,
            "claims": [],
            "skipped": [
                SkippedItem(
                    hint="No public GitHub repository link found in PDF text.",
                    reason_code=ReasonCode.NO_REPO,
                ),
                SkippedItem(
                    hint="No parseable tables found in paper.",
                    reason_code=ReasonCode.NO_REPO,
                ),
            ],
        }
    )
    base_unv = next(
        v for v in verdicts_file.verdicts if v.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    )
    no_table_verdicts = verdicts_file.model_copy(
        update={
            "verdicts": [
                base_unv.model_copy(
                    update={
                        "claim_id": f"pdf:1234567890ab#skipped.{i}",
                        "reason_code": ReasonCode.NO_REPO,
                    }
                )
                for i in range(2)
            ]
        }
    )
    out = MeshReporter().render(no_table_claims, no_table_verdicts)
    for fmt in ("report.md", "report.html"):
        assert "to check these values" not in out[fmt]
        assert "if you want to inspect the repository." in out[fmt]
