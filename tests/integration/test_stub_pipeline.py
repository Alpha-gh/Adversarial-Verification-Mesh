"""End-to-end offline tests for the stub CLI pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
from typer.testing import CliRunner

from mesh.cli import app
from mesh.contracts import ClaimsFile, ReasonCode, VerdictKind, VerdictsFile
from mesh.contracts.export_schema import DEFAULT_SCHEMA_DIR


def _load_schema(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (DEFAULT_SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8")
    )
    return data


def test_mesh_all_writes_schema_valid_outputs(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        ["all", "https://arxiv.org/abs/2401.01234", "--runs-dir", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    job_dir = Path(result.output.strip())
    assert job_dir.parent == tmp_path

    claims_path = job_dir / "claims.json"
    verdicts_path = job_dir / "verdicts.json"
    assert claims_path.is_file()
    assert verdicts_path.is_file()

    claims_payload = json.loads(claims_path.read_text(encoding="utf-8"))
    verdicts_payload = json.loads(verdicts_path.read_text(encoding="utf-8"))

    claims_model = ClaimsFile.model_validate(claims_payload)
    verdicts_model = VerdictsFile.model_validate(verdicts_payload)
    jsonschema.validate(instance=claims_payload, schema=_load_schema("claims_file"))
    jsonschema.validate(instance=verdicts_payload, schema=_load_schema("verdicts_file"))

    assert len(verdicts_model.verdicts) == len(claims_model.claims) + len(claims_model.skipped)
    skipped_verdicts = [
        v for v in verdicts_model.verdicts if v.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    ]
    assert len(skipped_verdicts) == 1
    assert skipped_verdicts[0].reason_code == ReasonCode.NO_REPO
