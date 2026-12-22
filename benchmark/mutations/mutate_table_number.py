# Stage 2 · Benchmark mutation injector · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Mutation injector: shift reported table number within or beyond tolerance."""

from __future__ import annotations

import argparse
from pathlib import Path

from common import (
    DEFAULT_CONFIG_PATH,
    copy_base_repo,
    format_reported_for_cell,
    load_base_claim,
    load_mutation_config,
    write_benchmark_case,
)


def apply_mutation(
    *,
    variant: str,
    config_path: Path | None = None,
    cases_dir: Path,
    repos_dir: Path,
) -> Path:
    """Copy base repo and shift claim.reported by the configured delta."""
    if variant not in {"table_within_tolerance", "table_beyond_tolerance"}:
        raise ValueError(f"Unsupported table_number variant: {variant!r}")

    config = load_mutation_config(config_path)
    spec = config["mutations"][variant]
    case_id = str(spec["case_id"])
    base_claim = load_base_claim(config)

    new_reported = round(base_claim.reported + float(spec["delta_reported"]), 6)
    new_cell_text = format_reported_for_cell(new_reported, base_claim.paper_ref.cell_unit)
    mutated_claim = base_claim.model_copy(
        update={
            "reported": new_reported,
            "paper_ref": base_claim.paper_ref.model_copy(update={"cell_text": new_cell_text}),
        }
    )

    dest_repo = copy_base_repo(config, repos_dir / case_id)
    return write_benchmark_case(
        schema_version=str(config["schema_version"]),
        case_id=case_id,
        description=str(spec["description"]),
        category=str(spec["category"]),
        repo_path=dest_repo,
        claim=mutated_claim,
        mutation=str(spec["mutation"]),
        expected_verdict=str(spec["expected_verdict"]),
        expected_reason_code=str(spec["expected_reason_code"]),
        cases_dir=cases_dir,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Shift reported table number.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument(
        "--variant",
        choices=("table_within_tolerance", "table_beyond_tolerance"),
        default="table_beyond_tolerance",
    )
    parser.add_argument("--cases-dir", type=Path, required=True)
    parser.add_argument("--repos-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    out = apply_mutation(
        variant=args.variant,
        config_path=args.config,
        cases_dir=args.cases_dir,
        repos_dir=args.repos_dir,
    )
    print(out)


if __name__ == "__main__":
    main()
