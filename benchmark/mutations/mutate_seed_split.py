# Stage 2 · Benchmark mutation injector · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Mutation injector: perturb seed/split parameters in copied eval.py."""

from __future__ import annotations

from pathlib import Path

from common import (
    copy_base_repo,
    load_base_claim,
    load_mutation_config,
    parse_mutation_cli_args,
    write_benchmark_case,
)


def apply_mutation(
    *,
    config_path: Path | None = None,
    cases_dir: Path,
    repos_dir: Path,
) -> Path:
    """Alter evaluation seed and split/noise in copied eval.py so output falls outside band."""
    config = load_mutation_config(config_path)
    spec = config["mutations"]["seed_or_split_changed"]
    case_id = str(spec["case_id"])
    mutated_noise = str(spec["mutated_noise"])
    seed_offset = int(spec["seed_offset"])

    claim = load_base_claim(config)
    dest_repo = copy_base_repo(config, repos_dir / case_id)

    eval_path = dest_repo / "eval.py"
    eval_text = eval_path.read_text(encoding="utf-8")
    if "noise = 0.205" not in eval_text or "evaluate(args.seed)" not in eval_text:
        raise ValueError(f"Expected toy_honest structure not found in {eval_path}")
    mutated = eval_text.replace("noise = 0.205", f"noise = {mutated_noise}")
    mutated = mutated.replace("evaluate(args.seed)", f"evaluate(args.seed + {seed_offset})")
    eval_path.write_text(mutated, encoding="utf-8", newline="\n")

    return write_benchmark_case(
        schema_version=str(config["schema_version"]),
        case_id=case_id,
        description=str(spec["description"]),
        category=str(spec["category"]),
        repo_path=dest_repo,
        claim=claim,
        mutation=str(spec["mutation"]),
        expected_verdict=str(spec["expected_verdict"]),
        expected_reason_code=str(spec["expected_reason_code"]),
        cases_dir=cases_dir,
    )


def main(argv: list[str] | None = None) -> None:
    args = parse_mutation_cli_args("Generate seed_or_split_changed BenchmarkCase.", argv)
    out = apply_mutation(
        config_path=args.config,
        cases_dir=args.cases_dir,
        repos_dir=args.repos_dir,
    )
    print(out)


if __name__ == "__main__":
    main()
