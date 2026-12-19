"""Contract validation, negative-case, and schema-drift tests."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from mesh.contracts import (
    BenchmarkCase,
    ClaimExtractor,
    ClaimRunner,
    ClaimsFile,
    Verdict,
    VerdictKind,
    VerdictsFile,
)
from mesh.contracts.export_schema import DEFAULT_SCHEMA_DIR, export_schemas
from mesh.orchestrator.stubs import FakeClaimExtractor, FakeClaimRunner

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"


def _load_json(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _load_yaml(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def _load_schema(name: str) -> dict[str, Any]:
    return _load_json(DEFAULT_SCHEMA_DIR / f"{name}.schema.json")


def test_claims_fixture_validates() -> None:
    payload = _load_json(FIXTURES_DIR / "claims.json")
    model = ClaimsFile.model_validate(payload)
    jsonschema.validate(instance=payload, schema=_load_schema("claims_file"))

    assert len(model.claims) == 1
    assert len(model.skipped) == 1
    assert model.skipped[0].reason_code == "NO_REPO"


def test_verdicts_fixture_validates_and_covers_all_four_verdicts() -> None:
    payload = _load_json(FIXTURES_DIR / "verdicts.json")
    model = VerdictsFile.model_validate(payload)
    jsonschema.validate(instance=payload, schema=_load_schema("verdicts_file"))

    seen = {v.verdict for v in model.verdicts}
    assert seen == set(VerdictKind)


@pytest.mark.parametrize(
    ("filename", "expected_category"),
    [
        ("case_valid_control.yaml", "valid_control"),
        ("case_seeded_error.yaml", "seeded_error"),
    ],
)
def test_benchmark_case_fixtures_validate(filename: str, expected_category: str) -> None:
    payload = _load_yaml(FIXTURES_DIR / filename)
    model = BenchmarkCase.model_validate(payload)
    jsonschema.validate(instance=payload, schema=_load_schema("benchmark_case"))

    assert model.category == expected_category


def test_rejects_unknown_verdict() -> None:
    verdict = copy.deepcopy(_load_json(FIXTURES_DIR / "verdicts.json")["verdicts"][0])
    verdict["verdict"] = "PROBABLY_FINE"

    with pytest.raises(ValidationError):
        Verdict.model_validate(verdict)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=verdict, schema=_load_schema("verdict"))


def test_rejects_missing_schema_version() -> None:
    claims_payload = copy.deepcopy(_load_json(FIXTURES_DIR / "claims.json"))
    del claims_payload["schema_version"]

    with pytest.raises(ValidationError):
        ClaimsFile.model_validate(claims_payload)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=claims_payload, schema=_load_schema("claims_file"))

    verdict_payload = copy.deepcopy(_load_json(FIXTURES_DIR / "verdicts.json")["verdicts"][0])
    del verdict_payload["schema_version"]

    with pytest.raises(ValidationError):
        Verdict.model_validate(verdict_payload)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=verdict_payload, schema=_load_schema("verdict"))


def test_rejects_bad_reason_code_and_mismatched_pair() -> None:
    base = _load_json(FIXTURES_DIR / "verdicts.json")["verdicts"][0]

    unknown_reason = copy.deepcopy(base)
    unknown_reason["reason_code"] = "NOT_A_REAL_REASON"
    with pytest.raises(ValidationError):
        Verdict.model_validate(unknown_reason)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=unknown_reason, schema=_load_schema("verdict"))

    mismatched_pair = copy.deepcopy(base)
    mismatched_pair["verdict"] = "MISMATCH"
    mismatched_pair["reason_code"] = "IN_BAND"
    with pytest.raises(ValidationError):
        Verdict.model_validate(mismatched_pair)


def test_rejects_unexpected_extra_field() -> None:
    claims_payload = copy.deepcopy(_load_json(FIXTURES_DIR / "claims.json"))
    claims_payload["unexpected_field"] = "nope"

    with pytest.raises(ValidationError):
        ClaimsFile.model_validate(claims_payload)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=claims_payload, schema=_load_schema("claims_file"))


def test_exported_schemas_match_committed() -> None:
    mismatches = export_schemas(DEFAULT_SCHEMA_DIR, check=True)
    assert mismatches == [], f"Schema drift detected: {mismatches}"


def test_stubs_conform_to_protocols() -> None:
    assert isinstance(FakeClaimExtractor(), ClaimExtractor)
    assert isinstance(FakeClaimRunner(), ClaimRunner)
