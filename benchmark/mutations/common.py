# Stage 2 · Benchmark mutation injector · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Shared deterministic helpers for Stage 2 benchmark mutation injectors."""

from __future__ import annotations

import argparse
import copy
import json
import shutil
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from mesh.contracts import BenchmarkCase, Claim, ClaimsFile

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = Path(__file__).resolve().with_name("config.yaml")
BENCHMARK_CASE_SCHEMA_PATH = REPO_ROOT / "contracts" / "schema" / "benchmark_case.schema.json"


def load_mutation_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load and validate the single YAML config driving all mutation injectors."""
    path = config_path or DEFAULT_CONFIG_PATH
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Mutation config must be a YAML mapping: {path}")
    return data


def _resolve_repo_relative(raw_path: str) -> Path:
    candidate = Path(raw_path)
    return candidate if candidate.is_absolute() else (REPO_ROOT / candidate)


def load_base_claim(config: dict[str, Any]) -> Claim:
    """Load the base Claim from config['base_claim'] and apply base_claim_overrides."""
    claim_path = _resolve_repo_relative(str(config["base_claim"]))
    raw = json.loads(claim_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "claims" in raw:
        claims_file = ClaimsFile.model_validate(raw)
        if not claims_file.claims:
            raise ValueError(f"No claims found in {claim_path}")
        claim_dict = claims_file.claims[0].model_dump(mode="json")
    else:
        claim_dict = Claim.model_validate(raw).model_dump(mode="json")

    overrides = copy.deepcopy(config.get("base_claim_overrides") or {})
    _deep_update(claim_dict, overrides)
    return Claim.model_validate(claim_dict)


def _deep_update(target: dict[str, Any], updates: dict[str, Any]) -> None:
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_update(target[key], value)
        else:
            target[key] = value


def copy_base_repo(config: dict[str, Any], dest_repo: Path) -> Path:
    """Deterministically copy the base repo into dest_repo without modifying the source."""
    base_repo = _resolve_repo_relative(str(config["base_repo"]))
    if not base_repo.is_dir():
        raise FileNotFoundError(f"Base repo directory not found: {base_repo}")
    if dest_repo.resolve() == base_repo.resolve():
        raise ValueError("Refusing to mutate base_repo in place")
    if dest_repo.exists():
        shutil.rmtree(dest_repo)
    dest_repo.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(base_repo, dest_repo, symlinks=False)
    return dest_repo


def write_benchmark_case(
    *,
    case_id: str,
    description: str,
    category: str,
    repo_path: Path,
    claim: Claim,
    mutation: str | None,
    expected_verdict: str,
    expected_reason_code: str,
    cases_dir: Path,
    schema_version: str = "1.0",
) -> Path:
    """Validate and deterministically write a BenchmarkCase YAML file into cases_dir."""
    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "case_id": case_id,
        "description": description,
        "category": category,
        "repo": repo_path.as_posix(),
        "claim": claim.model_dump(mode="json"),
        "mutation": mutation,
        "expected_verdict": expected_verdict,
        "expected_reason_code": expected_reason_code,
    }
    validated = BenchmarkCase.model_validate(payload)
    serialized_dict = validated.model_dump(mode="json")

    if BENCHMARK_CASE_SCHEMA_PATH.is_file():
        schema = json.loads(BENCHMARK_CASE_SCHEMA_PATH.read_text(encoding="utf-8"))
        jsonschema.validate(instance=serialized_dict, schema=schema)

    cases_dir.mkdir(parents=True, exist_ok=True)
    out_path = cases_dir / f"{case_id}.yaml"
    yaml_text = yaml.safe_dump(serialized_dict, sort_keys=False, allow_unicode=False)
    if not yaml_text.endswith("\n"):
        yaml_text += "\n"
    out_path.write_text(yaml_text, encoding="utf-8", newline="\n")
    return out_path


def format_reported_for_cell(reported: float, cell_unit: str) -> str:
    """Format reported fraction/percent consistently for paper_ref.cell_text."""
    if cell_unit.strip().lower() == "percent":
        return f"{reported * 100.0:.1f}"
    return f"{reported:.3f}"


def parse_mutation_cli_args(
    description: str,
    argv: list[str] | None = None,
) -> argparse.Namespace:
    """Parse required --cases-dir and --repos-dir arguments for mutation CLIs."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to benchmark mutation config YAML.",
    )
    parser.add_argument(
        "--cases-dir",
        type=Path,
        required=True,
        help="Target directory where generated BenchmarkCase YAML files are written.",
    )
    parser.add_argument(
        "--repos-dir",
        type=Path,
        required=True,
        help="Target directory where copied & mutated repository directories are written.",
    )
    return parser.parse_args(argv)
