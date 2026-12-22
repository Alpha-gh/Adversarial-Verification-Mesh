# Stage 2 · Benchmark mutation injector · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Mutation injector: remove dependency pin so eval.py hits ImportError."""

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
    """Remove dependency pin from requirements.txt and inject uninstalled import in eval.py."""
    config = load_mutation_config(config_path)
    spec = config["mutations"]["dep_pin_removed"]
    case_id = str(spec["case_id"])
    removed_pkg = str(spec["removed_package"]).lower()
    missing_import = str(spec["missing_import"])

    claim = load_base_claim(config)
    dest_repo = copy_base_repo(config, repos_dir / case_id)

    req_path = dest_repo / "requirements.txt"
    if req_path.is_file():
        kept_lines = [
            line
            for line in req_path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().lower().startswith(removed_pkg)
        ]
        req_text = ("\n".join(kept_lines) + "\n") if kept_lines else ""
        req_path.write_text(req_text, encoding="utf-8", newline="\n")

    eval_path = dest_repo / "eval.py"
    eval_text = eval_path.read_text(encoding="utf-8")
    eval_path.write_text(
        f"import {missing_import}  # mutated: unpinned missing dependency\n{eval_text}",
        encoding="utf-8",
        newline="\n",
    )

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
    args = parse_mutation_cli_args("Generate dep_pin_removed BenchmarkCase.", argv)
    out = apply_mutation(
        config_path=args.config,
        cases_dir=args.cases_dir,
        repos_dir=args.repos_dir,
    )
    print(out)


if __name__ == "__main__":
    main()
