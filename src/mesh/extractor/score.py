"""Pure-code Stage 1 gold-claims loader and cell-coordinate scorer (no LLM)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from mesh.contracts.models import Claim, ClaimsFile
from mesh.ingest.cells import parse_cell_value

_CLAIM_ID_RIGHT_RE = re.compile(r"#(.+)\.r(\d+)\.c(\d+)$")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9_]+")

CellKey = tuple[str, int, int]


@dataclass(frozen=True)
class GoldClaimEntry:
    """Single gold claim annotation with its ``runnable`` flag."""

    claim: Claim
    runnable: bool
    note: str = ""


@dataclass(frozen=True)
class GoldPaperFile:
    """Validated per-paper gold claims annotation file."""

    arxiv_id: str
    sample: bool
    claims: tuple[GoldClaimEntry, ...]
    notes: str = ""
    source_path: Path | None = None


@dataclass(frozen=True)
class PaperScore:
    """Per-paper precision, runnable recall, and ungrounded counts."""

    arxiv_id: str
    missing_claims_file: bool
    matched_extracted: int
    total_extracted: int
    matched_runnable_gold: int
    total_runnable_gold: int
    total_gold: int
    ungrounded_count: int
    ungrounded_claim_ids: tuple[str, ...] = ()

    @property
    def precision(self) -> float | None:
        if self.total_extracted == 0:
            return None
        return self.matched_extracted / self.total_extracted

    @property
    def recall_runnable(self) -> float | None:
        if self.total_runnable_gold == 0:
            return None
        return self.matched_runnable_gold / self.total_runnable_gold


@dataclass(frozen=True)
class ScoreReport:
    """Aggregate scoring report across real (and optionally sample) gold papers."""

    paper_scores: tuple[PaperScore, ...]
    real_papers_scored: int
    sample_papers_scored: int
    sample_files_skipped: int
    missing_claims_papers: tuple[str, ...]
    matched_extracted: int
    total_extracted: int
    matched_runnable_gold: int
    total_runnable_gold: int
    ungrounded_count: int

    @property
    def precision(self) -> float | None:
        if self.total_extracted == 0:
            return None
        return self.matched_extracted / self.total_extracted

    @property
    def recall_runnable(self) -> float | None:
        if self.total_runnable_gold == 0:
            return None
        return self.matched_runnable_gold / self.total_runnable_gold

    @property
    def ungrounded_ok(self) -> bool:
        return self.ungrounded_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "real_papers_scored": self.real_papers_scored,
            "sample_papers_scored": self.sample_papers_scored,
            "sample_files_skipped": self.sample_files_skipped,
            "missing_claims_papers": list(self.missing_claims_papers),
            "precision": self.precision,
            "matched_extracted": self.matched_extracted,
            "total_extracted": self.total_extracted,
            "recall_runnable": self.recall_runnable,
            "matched_runnable_gold": self.matched_runnable_gold,
            "total_runnable_gold": self.total_runnable_gold,
            "ungrounded_count": self.ungrounded_count,
            "ungrounded_ok": self.ungrounded_ok,
            "papers": [
                {
                    "arxiv_id": ps.arxiv_id,
                    "missing_claims_file": ps.missing_claims_file,
                    "precision": ps.precision,
                    "matched_extracted": ps.matched_extracted,
                    "total_extracted": ps.total_extracted,
                    "recall_runnable": ps.recall_runnable,
                    "matched_runnable_gold": ps.matched_runnable_gold,
                    "total_runnable_gold": ps.total_runnable_gold,
                    "total_gold": ps.total_gold,
                    "ungrounded_count": ps.ungrounded_count,
                    "ungrounded_claim_ids": list(ps.ungrounded_claim_ids),
                }
                for ps in self.paper_scores
            ],
        }


def normalize_table_slug(raw_table: str) -> str:
    """Normalize table labels with colons, dots, spaces, or underscores consistently."""
    lowered = raw_table.strip().lower().replace(":", "_").replace(".", "_")
    return _SLUG_NON_ALNUM_RE.sub("_", lowered).strip("_")


def parse_claim_cell_key(claim: Claim) -> CellKey:
    """Parse ``(table_slug, row, column)`` from the right end of ``claim.claim_id``.

    Parsing from the right ensures table labels containing dots (``tab.2``), colons
    (``tab:main``), or underscores (``tab_main_v2``) round-trip cleanly.
    """
    match = _CLAIM_ID_RIGHT_RE.search(claim.claim_id)
    if match is None:
        msg = (
            f"Claim ID {claim.claim_id!r} does not end with '#<table>.r<row>.c<col>' "
            "coordinate suffix."
        )
        raise ValueError(msg)
    table_part = match.group(1)
    row = int(match.group(2))
    col = int(match.group(3))
    return (normalize_table_slug(table_part), row, col)


def _is_cell_text_grounded(claim: Claim) -> bool:
    parsed = parse_cell_value(claim.paper_ref.cell_text)
    if parsed.value is None:
        return False
    expected = (
        float(Decimal(str(parsed.value)) / Decimal(100))
        if claim.paper_ref.cell_unit == "percent"
        else float(parsed.value)
    )
    tol = max(claim.reported_resolution, 1e-9)
    return abs(claim.reported - expected) <= tol


def load_gold_file(path: Path) -> GoldPaperFile:
    """Load and validate a single per-paper gold claims JSON file."""
    raw = json.loads(path.read_bytes().decode("utf-8"))
    if not isinstance(raw, dict):
        msg = f"Gold file {path} must contain a JSON object."
        raise ValueError(msg)
    arxiv_id = str(raw.get("arxiv_id", "")).strip()
    if not arxiv_id:
        msg = f"Gold file {path} is missing non-empty 'arxiv_id'."
        raise ValueError(msg)
    is_sample = bool(raw.get("sample", False))
    notes = str(raw.get("notes", ""))
    raw_claims = raw.get("claims")
    if not isinstance(raw_claims, list):
        msg = f"Gold file {path} must contain a 'claims' list."
        raise ValueError(msg)

    entries: list[GoldClaimEntry] = []
    for idx, item in enumerate(raw_claims):
        if not isinstance(item, dict):
            msg = f"Gold entry {idx} in {path} must be an object."
            raise ValueError(msg)
        runnable = item.get("runnable")
        if not isinstance(runnable, bool):
            msg = f"Gold entry {idx} in {path} requires boolean 'runnable'."
            raise ValueError(msg)
        claim_obj = Claim.model_validate(item.get("claim"))
        # Ensure cell coordinates parse cleanly on load.
        parse_claim_cell_key(claim_obj)
        entries.append(
            GoldClaimEntry(
                claim=claim_obj,
                runnable=runnable,
                note=str(item.get("note", "")),
            )
        )

    return GoldPaperFile(
        arxiv_id=arxiv_id,
        sample=is_sample,
        claims=tuple(entries),
        notes=notes,
        source_path=path,
    )


def load_gold_dir(
    gold_dir: Path,
    *,
    include_samples: bool = False,
) -> tuple[list[GoldPaperFile], int]:
    """Load gold claim JSON files, skipping ``sample: true`` files by default.

    Returns ``(loaded_papers, sample_files_skipped)``.
    """
    loaded: list[GoldPaperFile] = []
    skipped_samples = 0
    for path in sorted(Path(gold_dir).glob("*.json")):
        gold = load_gold_file(path)
        if gold.sample and not include_samples:
            skipped_samples += 1
            continue
        loaded.append(gold)
    return loaded, skipped_samples


def load_claims_dir(claims_dir: Path) -> dict[str, ClaimsFile]:
    """Load extracted ``ClaimsFile`` JSON files keyed by ``paper.arxiv_id``."""
    by_id: dict[str, ClaimsFile] = {}
    root = Path(claims_dir)
    for path in sorted(root.rglob("*.json")):
        if path.name == "dropped.json":
            continue
        try:
            raw = json.loads(path.read_bytes().decode("utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict) or "paper" not in raw or "claims" not in raw:
            continue
        claims_file = ClaimsFile.model_validate(raw)
        if claims_file.paper.arxiv_id:
            by_id[claims_file.paper.arxiv_id] = claims_file
    return by_id


def score_paper(gold: GoldPaperFile, claims_file: ClaimsFile | None) -> PaperScore:
    """Score extracted claims for one paper against its gold claims by cell coordinate."""
    gold_by_key: dict[CellKey, GoldClaimEntry] = {
        parse_claim_cell_key(entry.claim): entry for entry in gold.claims
    }
    runnable_keys = {key for key, entry in gold_by_key.items() if entry.runnable}
    total_runnable = len(runnable_keys)

    if claims_file is None:
        return PaperScore(
            arxiv_id=gold.arxiv_id,
            missing_claims_file=True,
            matched_extracted=0,
            total_extracted=0,
            matched_runnable_gold=0,
            total_runnable_gold=total_runnable,
            total_gold=len(gold.claims),
            ungrounded_count=0,
            ungrounded_claim_ids=(),
        )

    matched_extracted = 0
    matched_runnable_keys: set[CellKey] = set()
    ungrounded_ids: list[str] = []

    for claim in claims_file.claims:
        key = parse_claim_cell_key(claim)
        cell_grounded = _is_cell_text_grounded(claim)
        gold_entry = gold_by_key.get(key)

        if gold_entry is not None:
            tol = max(gold_entry.claim.reported_resolution, 1e-9)
            value_matches = abs(claim.reported - gold_entry.claim.reported) <= tol
            if cell_grounded and value_matches:
                matched_extracted += 1
                if key in runnable_keys:
                    matched_runnable_keys.add(key)
            else:
                ungrounded_ids.append(claim.claim_id)
        else:
            if not cell_grounded:
                ungrounded_ids.append(claim.claim_id)

    return PaperScore(
        arxiv_id=gold.arxiv_id,
        missing_claims_file=False,
        matched_extracted=matched_extracted,
        total_extracted=len(claims_file.claims),
        matched_runnable_gold=len(matched_runnable_keys),
        total_runnable_gold=total_runnable,
        total_gold=len(gold.claims),
        ungrounded_count=len(ungrounded_ids),
        ungrounded_claim_ids=tuple(ungrounded_ids),
    )


def score_directories(
    claims_dir: Path,
    gold_dir: Path,
    *,
    include_samples: bool = False,
) -> ScoreReport:
    """Score a directory of extracted ``ClaimsFile`` JSONs against a gold directory."""
    gold_papers, skipped_samples = load_gold_dir(gold_dir, include_samples=include_samples)
    extracted_by_id = load_claims_dir(claims_dir)

    paper_scores: list[PaperScore] = []
    missing: list[str] = []
    real_count = 0
    sample_count = 0
    matched_ext = 0
    total_ext = 0
    matched_run = 0
    total_run = 0
    ungrounded = 0

    for gold in gold_papers:
        if gold.sample:
            sample_count += 1
        else:
            real_count += 1
        cf = extracted_by_id.get(gold.arxiv_id)
        ps = score_paper(gold, cf)
        paper_scores.append(ps)
        if ps.missing_claims_file:
            missing.append(gold.arxiv_id)
        matched_ext += ps.matched_extracted
        total_ext += ps.total_extracted
        matched_run += ps.matched_runnable_gold
        total_run += ps.total_runnable_gold
        ungrounded += ps.ungrounded_count

    return ScoreReport(
        paper_scores=tuple(paper_scores),
        real_papers_scored=real_count,
        sample_papers_scored=sample_count,
        sample_files_skipped=skipped_samples,
        missing_claims_papers=tuple(missing),
        matched_extracted=matched_ext,
        total_extracted=total_ext,
        matched_runnable_gold=matched_run,
        total_runnable_gold=total_run,
        ungrounded_count=ungrounded,
    )


def _fmt_ratio(num: int, den: int) -> str:
    if den == 0:
        return f"n/a ({num}/{den})"
    return f"{num / den:.3f} ({num}/{den})"


def format_score_report(report: ScoreReport) -> str:
    """Format a human-readable scoring report with explicit denominators."""
    lines: list[str] = [
        "Stage 1 Claim Extraction Score Report",
        f"Real gold papers scored: {report.real_papers_scored}",
        f"Sample gold papers scored: {report.sample_papers_scored} "
        f"(skipped: {report.sample_files_skipped})",
        "",
    ]

    if not report.paper_scores:
        lines.append("No gold papers matched the selection criteria.")
    else:
        for ps in report.paper_scores:
            status = "MISSING CLAIMS" if ps.missing_claims_file else "OK"
            lines.append(
                f"  {ps.arxiv_id} [{status}]: "
                f"precision {_fmt_ratio(ps.matched_extracted, ps.total_extracted)} | "
                f"recall {_fmt_ratio(ps.matched_runnable_gold, ps.total_runnable_gold)} | "
                f"ungrounded {ps.ungrounded_count}/{ps.total_extracted}"
            )

    lines.extend(
        [
            "",
            f"OVERALL: "
            f"precision {_fmt_ratio(report.matched_extracted, report.total_extracted)} | "
            f"recall {_fmt_ratio(report.matched_runnable_gold, report.total_runnable_gold)} | "
            f"ungrounded {report.ungrounded_count}/{report.total_extracted}",
        ]
    )
    if report.missing_claims_papers:
        lines.append(
            f"Missing extracted claims files ({len(report.missing_claims_papers)}): "
            f"{', '.join(report.missing_claims_papers)}"
        )
    if report.ungrounded_count > 0:
        lines.append(
            f"WARNING: {report.ungrounded_count} ungrounded claim(s) detected (target: 0)."
        )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mesh.extractor.score",
        description="Score extracted Stage 1 claims against gold annotations by cell coordinate.",
    )
    parser.add_argument(
        "claims_dir",
        type=Path,
        help="Directory containing extracted ClaimsFile JSONs.",
    )
    parser.add_argument(
        "gold_dir",
        type=Path,
        help="Directory containing per-paper gold JSON files.",
    )
    parser.add_argument(
        "--include-samples",
        action="store_true",
        help="Include gold files marked with 'sample': true (excluded by default).",
    )
    parser.add_argument(
        "--strict-ungrounded",
        action="store_true",
        help="Exit non-zero if any ungrounded claim is detected.",
    )
    parser.add_argument(
        "--json",
        dest="json_out",
        type=Path,
        default=None,
        help="Optional path to write machine-readable score report JSON.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    report = score_directories(
        args.claims_dir,
        args.gold_dir,
        include_samples=args.include_samples,
    )
    print(format_score_report(report))
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_bytes((json.dumps(report.to_dict(), indent=2) + "\n").encode("utf-8"))
    if args.strict_ungrounded and not report.ungrounded_ok:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
