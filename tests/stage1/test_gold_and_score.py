"""Tests for benchmark/gold_claims loading, coordinate parsing, and Stage 1 scorer."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from mesh.contracts.enums import OutputKind, ToleranceMode
from mesh.contracts.models import (
    Claim,
    ClaimsFile,
    EntrySpec,
    ExtractionTrace,
    NeedsSpec,
    OutputSpec,
    PaperInfo,
    PaperRef,
    Provenance,
    RepoRef,
    Tolerance,
)
from mesh.extractor.score import (
    format_score_report,
    load_gold_dir,
    load_gold_file,
    parse_claim_cell_key,
    score_directories,
)
from mesh.extractor.score import main as score_main

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLD_DIR = REPO_ROOT / "benchmark" / "gold_claims"
CLAIM_SCHEMA_PATH = REPO_ROOT / "contracts" / "schema" / "claim.schema.json"


def _mk_claim(
    claim_id: str,
    *,
    table: str = "tab:main",
    cell_text: str = "84.50%",
    cell_unit: str = "percent",
    reported: float = 0.845,
    resolution: float = 0.0001,
) -> Claim:
    return Claim(
        schema_version="1.0",
        claim_id=claim_id,
        paper_ref=PaperRef(
            table=table,
            row_label="Baseline",
            column_label="Acc (%)",
            cell_text=cell_text,
            cell_unit=cell_unit,
        ),
        dataset="ImageNet",
        metric="Acc",
        reported=reported,
        reported_resolution=resolution,
        tolerance=Tolerance(mode=ToleranceMode.ABS, value=0.005),
        entry=EntrySpec(
            argv=["python", "scripts/eval.py"],
            cwd=".",
            timeout_s=120,
            seed=None,
            deterministic=False,
            output=OutputSpec(kind=OutputKind.REGEX, pattern=r"Acc: ([0-9.]+)"),
        ),
        needs=NeedsSpec(gpu=False, artifacts=[]),
        provenance=Provenance(model="m", prompt_hash="h", confidence=0.9),
    )


def test_all_sample_gold_files_validate_against_model_and_schema() -> None:
    claim_schema = json.loads(CLAIM_SCHEMA_PATH.read_text(encoding="utf-8"))
    gold_files, skipped = load_gold_dir(GOLD_DIR, include_samples=True)
    assert len(gold_files) == 3
    assert skipped == 0
    assert all(g.sample is True for g in gold_files)
    for gold in gold_files:
        for entry in gold.claims:
            jsonschema.validate(instance=entry.claim.model_dump(mode="json"), schema=claim_schema)

    # By default, sample files are skipped so they never inflate recall!
    real_files, skipped_default = load_gold_dir(GOLD_DIR, include_samples=False)
    assert real_files == []
    assert skipped_default == 3


@pytest.mark.parametrize(
    ("claim_id", "expected_key"),
    [
        ("arxiv:2401.01234v2#tab:main.r2.c1", ("tab_main", 2, 1)),
        ("arxiv:2401.01234v2#tab.2.r3.c4", ("tab_2", 3, 4)),
        ("arxiv:2401.01234v2#tab_main_v2.r10.c0", ("tab_main_v2", 10, 0)),
        ("arxiv:2401.01234v2#sec1.tab.2:a.r5.c2", ("sec1_tab_2_a", 5, 2)),
    ],
)
def test_parse_claim_cell_key_from_right_handles_dots_colons_underscores(
    claim_id: str,
    expected_key: tuple[str, int, int],
) -> None:
    assert parse_claim_cell_key(_mk_claim(claim_id)) == expected_key


def test_scorer_skips_samples_counts_missing_claims_and_prints_denominators(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gold_dir = tmp_path / "gold"
    claims_dir = tmp_path / "claims"
    gold_dir.mkdir()
    claims_dir.mkdir()

    # Copy sample_2401.01234v2 as a REAL gold paper (sample: false)
    sample_raw = json.loads((GOLD_DIR / "sample_2401.01234v2.json").read_text(encoding="utf-8"))
    sample_raw["sample"] = False
    (gold_dir / "2401.01234v2.json").write_text(json.dumps(sample_raw), encoding="utf-8")

    # Add a second REAL gold paper with NO extracted claims file -> 0 recall, listed!
    missing_raw = json.loads((GOLD_DIR / "sample_2401.05678v1.json").read_text(encoding="utf-8"))
    missing_raw["sample"] = False
    (gold_dir / "2401.05678v1.json").write_text(json.dumps(missing_raw), encoding="utf-8")

    # Also drop a sample file that MUST be skipped by default
    (gold_dir / "sample_2401.09999v1.json").write_text(
        (GOLD_DIR / "sample_2401.09999v1.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    # Extracted claims for 2401.01234v2: 1 matching runnable claim + 1 ungrounded claim
    cf = ClaimsFile(
        schema_version="1.0",
        paper=PaperInfo(arxiv_id="2401.01234v2", title="MeshNet"),
        repo=RepoRef(url="https://github.com/acme/meshnet", commit="a" * 40),
        claims=[
            _mk_claim("arxiv:2401.01234v2#tab:main.r2.c1", reported=0.845, cell_text="84.50%"),
            _mk_claim(
                "arxiv:2401.01234v2#tab:main.r4.c1",
                reported=0.999,
                cell_text="91.2%",
                resolution=0.001,
            ),
        ],
        skipped=[],
        extraction_trace=ExtractionTrace(model="m", prompt_hash="h", tokens=100, cost=0.0),
    )
    (claims_dir / "2401.01234v2.json").write_text(cf.model_dump_json(indent=2), encoding="utf-8")

    report = score_directories(claims_dir, gold_dir, include_samples=False)
    assert report.real_papers_scored == 2
    assert report.sample_papers_scored == 0
    assert report.sample_files_skipped == 1
    assert report.missing_claims_papers == ("2401.05678v1",)
    assert report.matched_extracted == 1
    assert report.total_extracted == 2
    assert report.matched_runnable_gold == 1
    assert report.total_runnable_gold == 4  # 2 from first paper + 2 from missing paper
    assert report.ungrounded_count == 1
    assert report.ungrounded_ok is False

    text = format_score_report(report)
    assert "Real gold papers scored: 2" in text
    assert "skipped: 1" in text
    assert "MISSING CLAIMS" in text
    assert "1/2" in text
    assert "1/4" in text

    # Default exit code is 0; --strict-ungrounded exits 1 when ungrounded > 0
    assert score_main([str(claims_dir), str(gold_dir)]) == 0
    captured = capsys.readouterr()
    assert "OVERALL:" in captured.out
    assert score_main([str(claims_dir), str(gold_dir), "--strict-ungrounded"]) == 1


def test_load_gold_file_rejects_invalid_claim(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps(
            {
                "arxiv_id": "2401.01234v2",
                "sample": False,
                "claims": [{"runnable": True, "claim": {"bad": "data"}}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(Exception):  # noqa: B017
        load_gold_file(bad)
