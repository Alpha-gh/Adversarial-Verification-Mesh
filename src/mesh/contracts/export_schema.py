"""Export Pydantic v2 contract models as deterministic JSON Schema files."""

import argparse
import json
import sys
from pathlib import Path

from pydantic import BaseModel

from mesh.contracts.models import (
    BenchmarkCase,
    Claim,
    ClaimsFile,
    RunConfig,
    Verdict,
    VerdictsFile,
)

SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "claims_file": ClaimsFile,
    "claim": Claim,
    "verdict": Verdict,
    "verdicts_file": VerdictsFile,
    "benchmark_case": BenchmarkCase,
    "run_config": RunConfig,
}

DEFAULT_SCHEMA_DIR = Path(__file__).resolve().parents[3] / "contracts" / "schema"


def render_schema(model: type[BaseModel]) -> str:
    """Serialize a model's JSON Schema deterministically with a trailing newline."""
    return json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n"


def export_schemas(output_dir: Path = DEFAULT_SCHEMA_DIR, *, check: bool = False) -> list[str]:
    """Write schemas to output_dir, or check for drift when check=True.

    Returns a list of mismatched or missing schema filenames (empty when clean).
    """
    mismatches: list[str] = []
    if not check:
        output_dir.mkdir(parents=True, exist_ok=True)

    for name, model in SCHEMA_MODELS.items():
        path = output_dir / f"{name}.schema.json"
        expected = render_schema(model)
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != expected:
                mismatches.append(path.name)
        else:
            path.write_text(expected, encoding="utf-8")

    return mismatches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export mesh contract JSON Schemas.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_SCHEMA_DIR,
        help="Target directory for *.schema.json files.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify committed schemas match live models without modifying files.",
    )
    args = parser.parse_args(argv)

    mismatches = export_schemas(args.output_dir, check=args.check)
    if args.check and mismatches:
        print(
            "Schema drift detected for: " + ", ".join(mismatches),
            file=sys.stderr,
        )
        print(
            "Run `uv run python -m mesh.contracts.export_schema` to regenerate.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
