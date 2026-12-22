# Stage 2 · Benchmark mutation injector · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Mutation injector: private dataset stub expecting UNVERIFIABLE_NO_ARTIFACTS / PRIVATE_DATA."""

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
    """Stub a missing private dataset in copied eval.py and claim.needs.artifacts."""
    config = load_mutation_config(config_path)
    spec = config["mutations"]["private_dataset_stub"]
    case_id = str(spec["case_id"])
    private_artifact = str(spec["private_artifact"])
    private_path = str(spec["private_path"])

    base_claim = load_base_claim(config)
    mutated_claim = base_claim.model_copy(
        update={"needs": base_claim.needs.model_copy(update={"artifacts": [private_artifact]})}
    )
    dest_repo = copy_base_repo(config, repos_dir / case_id)

    eval_path = dest_repo / "eval.py"
    eval_text = eval_path.read_text(encoding="utf-8")
    stub_block = (
        "import pathlib as _mesh_pathlib\n"
        "import sys as _mesh_sys\n"
        f"if not _mesh_pathlib.Path({private_path!r}).is_file():\n"
        f"    print('MESH_PRIVATE_DATA: private dataset is not available: {private_path}', "
        "file=_mesh_sys.stderr)\n"
        "    raise SystemExit(1)\n"
    )
    if "def main() -> None:\n" not in eval_text:
        raise ValueError(f"Expected main() in {eval_path}")
    indented_stub = "\n".join(f"    {line}" for line in stub_block.splitlines()) + "\n"
    eval_path.write_text(
        eval_text.replace("def main() -> None:\n", f"def main() -> None:\n{indented_stub}"),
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
    args = parse_mutation_cli_args("Generate private_dataset_stub BenchmarkCase.", argv)
    out = apply_mutation(
        config_path=args.config,
        cases_dir=args.cases_dir,
        repos_dir=args.repos_dir,
    )
    print(out)


if __name__ == "__main__":
    main()
