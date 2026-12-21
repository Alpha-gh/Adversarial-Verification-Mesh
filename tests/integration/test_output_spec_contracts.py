"""Contract tests for OutputSpec.occurrence and regex capture-group validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from mesh.contracts import (
    BenchmarkCase,
    Claim,
    ClaimsFile,
    OutputKind,
    OutputOccurrence,
    OutputSpec,
    VerdictsFile,
)
from mesh.contracts.export_schema import DEFAULT_SCHEMA_DIR, export_schemas

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"


def _load_schema(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (DEFAULT_SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8")
    )
    return data


def test_existing_fixtures_validate_with_default_occurrence() -> None:
    claims_payload = json.loads((FIXTURES_DIR / "claims.json").read_text(encoding="utf-8"))
    claims_model = ClaimsFile.model_validate(claims_payload)
    jsonschema.validate(instance=claims_payload, schema=_load_schema("claims_file"))
    assert claims_model.claims[0].entry.output.occurrence == OutputOccurrence.ONLY

    pdf_claims_payload = json.loads(
        (FIXTURES_DIR / "claims_pdf_upload.json").read_text(encoding="utf-8")
    )
    pdf_claims_model = ClaimsFile.model_validate(pdf_claims_payload)
    jsonschema.validate(instance=pdf_claims_payload, schema=_load_schema("claims_file"))
    assert pdf_claims_model.claims[0].entry.output.occurrence == OutputOccurrence.ONLY

    verdicts_payload = json.loads((FIXTURES_DIR / "verdicts.json").read_text(encoding="utf-8"))
    VerdictsFile.model_validate(verdicts_payload)
    jsonschema.validate(instance=verdicts_payload, schema=_load_schema("verdicts_file"))

    for case_name in ("case_valid_control.yaml", "case_seeded_error.yaml"):
        case_payload = yaml.safe_load((FIXTURES_DIR / case_name).read_text(encoding="utf-8"))
        BenchmarkCase.model_validate(case_payload)
        jsonschema.validate(instance=case_payload, schema=_load_schema("benchmark_case"))


def test_new_occurrence_and_distinct_label_fixtures_validate() -> None:
    last_payload = json.loads(
        (FIXTURES_DIR / "claim_occurrence_last.json").read_text(encoding="utf-8")
    )
    last_claim = Claim.model_validate(last_payload)
    jsonschema.validate(instance=last_payload, schema=_load_schema("claim"))
    assert last_claim.entry.output.occurrence == OutputOccurrence.LAST

    distinct_payload = json.loads(
        (FIXTURES_DIR / "claims_distinct_labels.json").read_text(encoding="utf-8")
    )
    distinct_file = ClaimsFile.model_validate(distinct_payload)
    jsonschema.validate(instance=distinct_payload, schema=_load_schema("claims_file"))
    assert len(distinct_file.claims) == 2
    metrics = {c.metric for c in distinct_file.claims}
    assert metrics == {"clean_accuracy", "adversarial_accuracy"}
    patterns = [c.entry.output.pattern for c in distinct_file.claims]
    assert patterns[0] != patterns[1]


def test_output_spec_occurrence_values() -> None:
    for value in ("only", "first", "last"):
        spec = OutputSpec(kind=OutputKind.REGEX, pattern=r"Acc:\s*([0-9.]+)", occurrence=value)  # type: ignore[arg-type]
        assert spec.occurrence.value == value

    with pytest.raises(ValidationError):
        OutputSpec(kind=OutputKind.REGEX, pattern=r"Acc:\s*([0-9.]+)", occurrence="second")  # type: ignore[arg-type]


def test_regex_validation_requires_valid_pattern_and_one_capture_group() -> None:
    # Valid: non-capturing group + exactly 1 capturing group.
    ok = OutputSpec(kind=OutputKind.REGEX, pattern=r"(?:Test|Val) acc:\s*([0-9.]+)")
    assert ok.occurrence == OutputOccurrence.ONLY

    # Invalid regex syntax.
    with pytest.raises(ValidationError, match="Invalid regex output pattern"):
        OutputSpec(kind=OutputKind.REGEX, pattern=r"Acc: ([0-9.+")

    # Zero capture groups.
    with pytest.raises(ValidationError, match="exactly 1 capture group"):
        OutputSpec(kind=OutputKind.REGEX, pattern=r"Acc:\s*[0-9.]+")

    # More than one capture group.
    with pytest.raises(ValidationError, match="exactly 1 capture group"):
        OutputSpec(kind=OutputKind.REGEX, pattern=r"(Test|Val) acc:\s*([0-9.]+)")

    # Non-regex kinds are not regex-validated.
    assert OutputSpec(kind=OutputKind.JSONPATH, pattern="$.metrics.acc").kind == OutputKind.JSONPATH
    assert OutputSpec(kind=OutputKind.CSV_CELL, pattern="row=1,col=acc").kind == OutputKind.CSV_CELL


def test_exported_schemas_have_no_drift() -> None:
    assert export_schemas(DEFAULT_SCHEMA_DIR, check=True) == []
