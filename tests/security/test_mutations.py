# Stage 2 · Security & mutation tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Tests for deterministic benchmark mutation injectors under benchmark/mutations."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import run_all
import yaml

from mesh.contracts import BenchmarkCase, ReasonCode, VerdictKind

REPO_ROOT = Path(__file__).resolve().parents[2]
MUTATIONS_DIR = REPO_ROOT / "benchmark" / "mutations"
CONFIG_PATH = MUTATIONS_DIR / "config.yaml"
BASE_REPO_DIR = REPO_ROOT / "fixtures" / "repos" / "toy_honest"
SCHEMA_PATH = REPO_ROOT / "contracts" / "schema" / "benchmark_case.schema.json"

EXPECTED_CASES: dict[str, tuple[VerdictKind, ReasonCode]] = {
    "mut_01_untouched_control": (VerdictKind.MATCH_WITHIN_TOLERANCE, ReasonCode.IN_BAND),
    "mut_02_table_within_tolerance": (VerdictKind.MATCH_WITHIN_TOLERANCE, ReasonCode.IN_BAND),
    "mut_03_table_beyond_tolerance": (VerdictKind.MISMATCH, ReasonCode.OUTSIDE_BAND),
    "mut_04_dep_pin_removed": (VerdictKind.BUILD_FAILED, ReasonCode.IMPORT_ERROR),
    "mut_05_flag_renamed": (VerdictKind.BUILD_FAILED, ReasonCode.MISSING_FLAG),
    "mut_06_seed_or_split_changed": (VerdictKind.MISMATCH, ReasonCode.OUTSIDE_BAND),
    "mut_07_private_dataset_stub": (
        VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        ReasonCode.PRIVATE_DATA,
    ),
    "mut_08_exceed_time_cap": (VerdictKind.UNVERIFIABLE_NO_ARTIFACTS, ReasonCode.TIMEOUT),
}


def _snapshot_tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _sha256_tree(root: Path) -> dict[str, str]:
    return {
        rel: hashlib.sha256(data).hexdigest()
        for rel, data in _snapshot_tree_bytes(root).items()
    }


def test_cli_requires_cases_dir_and_repos_dir(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(MUTATIONS_DIR / "run_all.py"), "--config", str(CONFIG_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "--cases-dir" in proc.stderr or "--repos-dir" in proc.stderr


def test_all_mutations_validate_against_contract_and_schema(tmp_path: Path) -> None:
    cases_dir = tmp_path / "cases"
    repos_dir = tmp_path / "repos"

    proc = subprocess.run(
        [
            sys.executable,
            str(MUTATIONS_DIR / "run_all.py"),
            "--config",
            str(CONFIG_PATH),
            "--cases-dir",
            str(cases_dir),
            "--repos-dir",
            str(repos_dir),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    yaml_files = sorted(cases_dir.glob("*.yaml"))
    assert {p.stem for p in yaml_files} == set(EXPECTED_CASES)

    for yaml_path in yaml_files:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        model = BenchmarkCase.model_validate(raw)
        jsonschema.validate(instance=raw, schema=schema)
        exp_verdict, exp_reason = EXPECTED_CASES[model.case_id]
        assert model.expected_verdict == exp_verdict
        assert model.expected_reason_code == exp_reason
        assert (repos_dir / model.case_id / "eval.py").is_file()

    # Verify dep_pin_removed actually removed pin and added missing import
    dep_repo = repos_dir / "mut_04_dep_pin_removed"
    assert "typing-extensions" not in (dep_repo / "requirements.txt").read_text(encoding="utf-8")
    assert "import mesh_missing_pinned_dep" in (dep_repo / "eval.py").read_text(encoding="utf-8")

    # Verify flag_renamed renamed --seed -> --random-seed in eval.py only
    flag_repo = repos_dir / "mut_05_flag_renamed"
    assert "--random-seed" in (flag_repo / "eval.py").read_text(encoding="utf-8")
    assert "--seed" not in (flag_repo / "eval.py").read_text(encoding="utf-8")


def test_mutations_are_byte_identical_across_repeated_runs(tmp_path: Path) -> None:
    cases_dir = tmp_path / "cases"
    repos_dir = tmp_path / "repos"

    run_all.run_all_mutations(config_path=CONFIG_PATH, cases_dir=cases_dir, repos_dir=repos_dir)
    first_cases = _snapshot_tree_bytes(cases_dir)
    first_repos = _snapshot_tree_bytes(repos_dir)

    run_all.run_all_mutations(config_path=CONFIG_PATH, cases_dir=cases_dir, repos_dir=repos_dir)
    second_cases = _snapshot_tree_bytes(cases_dir)
    second_repos = _snapshot_tree_bytes(repos_dir)

    assert first_cases == second_cases
    assert first_repos == second_repos


def test_mutations_never_modify_base_repo_in_place(tmp_path: Path) -> None:
    before = _sha256_tree(BASE_REPO_DIR)
    run_all.run_all_mutations(
        config_path=CONFIG_PATH,
        cases_dir=tmp_path / "cases",
        repos_dir=tmp_path / "repos",
    )
    after = _sha256_tree(BASE_REPO_DIR)
    assert before == after

    with pytest.raises(ValueError, match="in place"):
        from common import copy_base_repo, load_mutation_config

        cfg = load_mutation_config(CONFIG_PATH)
        copy_base_repo(cfg, BASE_REPO_DIR)
