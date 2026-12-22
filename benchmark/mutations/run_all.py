# Stage 2 · Benchmark mutation injector · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Run all configured Stage 2 benchmark mutation injectors deterministically."""

from __future__ import annotations

from pathlib import Path

import mutate_control
import mutate_dependency_pin
import mutate_flag_rename
import mutate_private_dataset
import mutate_seed_split
import mutate_table_number
import mutate_timeout
from common import parse_mutation_cli_args


def run_all_mutations(
    *,
    config_path: Path | None = None,
    cases_dir: Path,
    repos_dir: Path,
) -> list[Path]:
    """Execute all configured benchmark mutations and return written YAML paths."""
    return [
        mutate_control.apply_mutation(
            config_path=config_path, cases_dir=cases_dir, repos_dir=repos_dir
        ),
        mutate_table_number.apply_mutation(
            variant="table_within_tolerance",
            config_path=config_path,
            cases_dir=cases_dir,
            repos_dir=repos_dir,
        ),
        mutate_table_number.apply_mutation(
            variant="table_beyond_tolerance",
            config_path=config_path,
            cases_dir=cases_dir,
            repos_dir=repos_dir,
        ),
        mutate_dependency_pin.apply_mutation(
            config_path=config_path, cases_dir=cases_dir, repos_dir=repos_dir
        ),
        mutate_flag_rename.apply_mutation(
            config_path=config_path, cases_dir=cases_dir, repos_dir=repos_dir
        ),
        mutate_seed_split.apply_mutation(
            config_path=config_path, cases_dir=cases_dir, repos_dir=repos_dir
        ),
        mutate_private_dataset.apply_mutation(
            config_path=config_path, cases_dir=cases_dir, repos_dir=repos_dir
        ),
        mutate_timeout.apply_mutation(
            config_path=config_path, cases_dir=cases_dir, repos_dir=repos_dir
        ),
    ]


def main(argv: list[str] | None = None) -> None:
    args = parse_mutation_cli_args("Run all benchmark mutation injectors.", argv)
    outputs = run_all_mutations(
        config_path=args.config,
        cases_dir=args.cases_dir,
        repos_dir=args.repos_dir,
    )
    for out in outputs:
        print(out)


if __name__ == "__main__":
    main()
