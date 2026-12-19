"""Minimal CLI for the mesh walking skeleton."""

from __future__ import annotations

import platform
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import typer

from mesh.contracts import (
    EnvSnapshot,
    RunConfig,
    SkippedItem,
    Verdict,
    VerdictKind,
    VerdictsFile,
)
from mesh.orchestrator.stubs import FakeClaimExtractor, FakeClaimRunner

app = typer.Typer(help="Deterministic Claim-to-Code Reproducibility Mesh CLI.")


def _default_run_config() -> RunConfig:
    return RunConfig(
        timeout_s=600,
        n_runs=1,
        cache_dir=".mesh-cache",
        max_cpus=2.0,
        max_mem_mb=4096,
        pids_limit=256,
        allowlist_hosts=["pypi.org", "files.pythonhosted.org", "huggingface.co", "github.com"],
        offline_phase_b=True,
    )


def _skipped_to_verdict(item: SkippedItem, index: int, arxiv_id: str) -> Verdict:
    return Verdict(
        schema_version="1.0",
        claim_id=f"arxiv:{arxiv_id}#skipped.{index}",
        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
        reason_code=item.reason_code,
        reported=None,
        measured_runs=[],
        measured_agg=None,
        delta=None,
        tolerance_applied=None,
        commands_run=[],
        runs=[],
        env=EnvSnapshot(
            image_digest="none",
            python=platform.python_version(),
            packages={},
            commit="none",
        ),
        seed=None,
        traceback=None,
        judge_version="0.1.0",
    )


@app.callback()
def main() -> None:
    """Deterministic Claim-to-Code Reproducibility Mesh."""


@app.command("all")
def run_all(
    arxiv_url: Annotated[str, typer.Argument(help="Public arXiv paper URL.")],
    runs_dir: Annotated[
        Path,
        typer.Option("--runs-dir", help="Base directory for job outputs."),
    ] = Path("runs"),
) -> None:
    """Run the stub end-to-end pipeline and write claims.json and verdicts.json."""
    job_id = uuid4().hex[:12]
    job_dir = runs_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    extractor = FakeClaimExtractor()
    runner = FakeClaimRunner()
    run_config = _default_run_config()

    claims_file = extractor.extract(arxiv_url)
    verdicts: list[Verdict] = [runner.run(claim, run_config) for claim in claims_file.claims]
    verdicts.extend(
        _skipped_to_verdict(item, index=idx, arxiv_id=claims_file.paper.arxiv_id)
        for idx, item in enumerate(claims_file.skipped)
    )

    verdicts_file = VerdictsFile(
        schema_version="1.0",
        job_id=job_id,
        arxiv_id=claims_file.paper.arxiv_id,
        created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        verdicts=verdicts,
    )

    claims_path = job_dir / "claims.json"
    verdicts_path = job_dir / "verdicts.json"
    claims_path.write_text(claims_file.model_dump_json(indent=2) + "\n", encoding="utf-8")
    verdicts_path.write_text(verdicts_file.model_dump_json(indent=2) + "\n", encoding="utf-8")

    typer.echo(str(job_dir))
