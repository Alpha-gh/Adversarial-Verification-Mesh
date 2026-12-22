# Stage 2 · Benchmark mutation injector · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Mutation injector: exceed configured wall-clock timeout cap."""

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
    """Inject a bounded sleep exceeding claim.entry.timeout_s into copied eval.py."""
    config = load_mutation_config(config_path)
    spec = config["mutations"]["exceed_time_cap"]
    case_id = str(spec["case_id"])
    sleep_seconds = int(spec["sleep_seconds"])
    claim_timeout_s = int(spec["claim_timeout_s"])

    base_claim = load_base_claim(config)
    mutated_claim = base_claim.model_copy(
        update={"entry": base_claim.entry.model_copy(update={"timeout_s": claim_timeout_s})}
    )
    dest_repo = copy_base_repo(config, repos_dir / case_id)

    eval_path = dest_repo / "eval.py"
    eval_text = eval_path.read_text(encoding="utf-8")
    sleep_line = f"    import time as _mesh_time; _mesh_time.sleep({sleep_seconds})\n"
    if "def main() -> None:\n" not in eval_text:
        raise ValueError(f"Expected main() in {eval_path}")
    eval_path.write_text(
        eval_text.replace("def main() -> None:\n", f"def main() -> None:\n{sleep_line}"),
        encoding="utf-8",
        newline="\n",
    )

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
    args = parse_mutation_cli_args("Generate exceed_time_cap BenchmarkCase.", argv)
    out = apply_mutation(
        config_path=args.config,
        cases_dir=args.cases_dir,
        repos_dir=args.repos_dir,
    )
    print(out)


if __name__ == "__main__":
    main()
