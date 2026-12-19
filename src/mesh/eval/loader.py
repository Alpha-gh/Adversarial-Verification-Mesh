"""Loader and validator for benchmark/cases/*.yaml files (no PDF or URL intake)."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from mesh.contracts import BenchmarkCase, Claim, ClaimsFile


class BenchmarkLoadError(ValueError):
    """Raised when a benchmark case YAML file cannot be loaded or validated."""


def load_benchmark_cases(
    cases_dir: Path,
    *,
    limit: int | None = None,
) -> list[BenchmarkCase]:
    """Load and strictly validate all *.yaml benchmark case files in sorted order."""
    if not cases_dir.is_dir():
        msg = f"Benchmark cases directory not found: {cases_dir}"
        raise BenchmarkLoadError(msg)

    paths = sorted(p for p in cases_dir.iterdir() if p.is_file() and p.suffix in {".yaml", ".yml"})
    if limit is not None:
        paths = paths[: max(0, limit)]

    cases: list[BenchmarkCase] = []
    for path in paths:
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            msg = f"Failed to parse benchmark case YAML {path}: {exc}"
            raise BenchmarkLoadError(msg) from exc

        if not isinstance(raw, dict):
            msg = f"Benchmark case {path} must contain a YAML mapping."
            raise BenchmarkLoadError(msg)

        try:
            cases.append(BenchmarkCase.model_validate(raw))
        except Exception as exc:
            msg = f"Invalid BenchmarkCase in {path}: {exc}"
            raise BenchmarkLoadError(msg) from exc

    return cases


def resolve_case_claim(case: BenchmarkCase, *, repo_root: Path | None = None) -> Claim:
    """Return a Claim instance from an inline BenchmarkCase.claim or JSON file path."""
    if isinstance(case.claim, Claim):
        return case.claim

    base = repo_root if repo_root is not None else Path.cwd()
    claim_path = Path(case.claim)
    if not claim_path.is_absolute():
        claim_path = base / claim_path
    if not claim_path.is_file():
        msg = f"Claim file referenced by case {case.case_id!r} not found: {claim_path}"
        raise BenchmarkLoadError(msg)

    payload = json.loads(claim_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and "claims" in payload:
        claims_file = ClaimsFile.model_validate(payload)
        if not claims_file.claims:
            msg = f"ClaimsFile referenced by case {case.case_id!r} has no claims: {claim_path}"
            raise BenchmarkLoadError(msg)
        return claims_file.claims[0]
    return Claim.model_validate(payload)
