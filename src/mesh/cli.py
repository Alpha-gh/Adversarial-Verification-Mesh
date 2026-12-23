"""Typer CLI for the Deterministic Claim-to-Code Reproducibility Mesh."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from mesh.contracts import ClaimsFile
from mesh.eval import BenchmarkLoadError, run_evaluation
from mesh.orchestrator import (
    ApprovalRequiredError,
    BudgetExceededError,
    ConfigError,
    InvalidInputURLError,
    InvalidTransitionError,
    JobRecord,
    MeshSettings,
    Orchestrator,
    OverlayTransitionError,
    OverlayValidationError,
    PdfIntakeError,
    PublicConfirmationRequiredError,
    format_approval_summary,
    load_settings,
    read_run_events,
    resolve_runner_spec,
)

app = typer.Typer(help="Deterministic Claim-to-Code Reproducibility Mesh CLI.")

ConfigOpt = Annotated[
    Path | None,
    typer.Option("--config", help="Optional TOML configuration file."),
]
RunsDirOpt = Annotated[
    Path | None,
    typer.Option("--runs-dir", help="Override runs base directory."),
]
RunnerOpt = Annotated[
    str | None,
    typer.Option(
        "--runner",
        help="Runner selector: 'stub' (default), 'sandbox'/'real', or 'module.path:ClassName'.",
    ),
]


def _build_orchestrator(
    config: Path | None,
    runs_dir: Path | None,
    *,
    runner: str | None = None,
) -> Orchestrator:
    settings: MeshSettings = load_settings(config)
    updates: dict[str, object] = {}
    if runs_dir is not None:
        updates["runs_dir"] = runs_dir
        updates["db_path"] = runs_dir / "mesh.db"
    if runner is not None:
        updates["stages"] = settings.stages.model_copy(
            update={"runner": resolve_runner_spec(runner)}
        )
    if updates:
        settings = settings.model_copy(update=updates)
    return Orchestrator(settings)


def _load_claims(path: Path) -> ClaimsFile:
    return ClaimsFile.model_validate_json(path.read_text(encoding="utf-8"))


@app.callback()
def main() -> None:
    """Deterministic Claim-to-Code Reproducibility Mesh."""


PdfOpt = Annotated[
    Path | None,
    typer.Option("--pdf", help="Local arXiv PDF file to validate and ingest."),
]
ArxivIdOpt = Annotated[
    str | None,
    typer.Option("--arxiv-id", help="Optional arXiv ID override when using --pdf."),
]
RepoUrlOpt = Annotated[
    str | None,
    typer.Option("--repo-url", help="Optional public github.com repository URL."),
]
ConfirmPublicOpt = Annotated[
    bool,
    typer.Option(
        "--confirm-public",
        help="Confirm this non-arXiv PDF may be shared with the LLM for extraction.",
    ),
]


def _create_job_from_inputs(
    orch: Orchestrator,
    *,
    arxiv_url: str | None,
    pdf: Path | None,
    arxiv_id: str | None,
    repo_url: str | None = None,
    confirm_public: bool = False,
) -> JobRecord:
    if arxiv_url is not None and pdf is not None:
        msg = "Provide exactly one input: either an arXiv URL or --pdf, not both."
        raise InvalidInputURLError(msg)
    if arxiv_url is None and pdf is None:
        msg = "Provide exactly one input: either an arXiv URL or --pdf."
        raise InvalidInputURLError(msg)
    if pdf is None:
        if arxiv_id is not None:
            msg = "--arxiv-id can only be used together with --pdf."
            raise InvalidInputURLError(msg)
        if repo_url is not None:
            msg = "--repo-url can only be used together with --pdf."
            raise InvalidInputURLError(msg)
        if confirm_public:
            msg = "--confirm-public can only be used together with --pdf."
            raise InvalidInputURLError(msg)
        assert arxiv_url is not None
        return orch.create_job(arxiv_url)

    job, _ = orch.create_job_from_pdf(
        pdf,
        arxiv_id_override=arxiv_id,
        repo_url=repo_url,
        confirm_public=confirm_public,
    )
    return job


@app.command("extract")
def cmd_extract(
    arxiv_url: Annotated[
        str | None,
        typer.Argument(help="Public arXiv abs or pdf URL."),
    ] = None,
    pdf: PdfOpt = None,
    arxiv_id: ArxivIdOpt = None,
    repo_url: RepoUrlOpt = None,
    confirm_public: ConfirmPublicOpt = False,
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
) -> None:
    """Validate URL or PDF, run Stage 1 extraction, and stop at AWAITING_APPROVAL."""
    try:
        orch = _build_orchestrator(config, runs_dir)
        job = _create_job_from_inputs(
            orch,
            arxiv_url=arxiv_url,
            pdf=pdf,
            arxiv_id=arxiv_id,
            repo_url=repo_url,
            confirm_public=confirm_public,
        )
        claims_file = orch.extract_job(job.job_id)
    except (
        InvalidInputURLError,
        PdfIntakeError,
        PublicConfirmationRequiredError,
        ConfigError,
        BudgetExceededError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Job ID: {job.job_id}")
    typer.echo("State: AWAITING_APPROVAL")
    typer.echo(f"Artifacts: {job.artifact_dir}")
    typer.echo(format_approval_summary(claims_file))


@app.command("run")
def cmd_run(
    job_id: Annotated[str, typer.Argument(help="Existing job ID.")],
    execute: Annotated[
        bool,
        typer.Option("--execute", help="Explicitly opt in to running Stage 2."),
    ] = False,
    approve: Annotated[
        bool,
        typer.Option("--approve", help="Record explicit approval before executing."),
    ] = False,
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
    runner: RunnerOpt = None,
) -> None:
    """Run (or resume) Stage 2 for an approved job."""
    try:
        orch = _build_orchestrator(config, runs_dir, runner=runner)
        if approve:
            orch.approve_job(job_id, approved_by="cli")
        verdicts_file = orch.run_job(job_id, execute=execute)
    except (
        KeyError,
        ConfigError,
        ApprovalRequiredError,
        BudgetExceededError,
        InvalidTransitionError,
        RuntimeError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    job = orch.store.require_job(job_id)
    typer.echo(f"Job ID: {job_id}")
    typer.echo(f"State: {job.state}")
    typer.echo(f"Verdicts: {len(verdicts_file.verdicts)}")


@app.command("report")
def cmd_report(
    job_id: Annotated[str, typer.Argument(help="Existing JUDGED job ID.")],
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
) -> None:
    """Generate report.md and report.html for a JUDGED job."""
    try:
        orch = _build_orchestrator(config, runs_dir)
        written = orch.report_job(job_id)
    except (KeyError, ConfigError, InvalidTransitionError, RuntimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Job ID: {job_id}")
    typer.echo("State: REPORTED")
    for name, path in sorted(written.items()):
        typer.echo(f"  {name}: {path}")


@app.command("rerun")
def cmd_rerun(
    overlay: Annotated[
        Path,
        typer.Option("--overlay", help="Author overlay YAML file to submit."),
    ],
    job_id: Annotated[
        str,
        typer.Option("--job", help="Existing job ID to attach the overlay to."),
    ],
    actor: Annotated[
        str,
        typer.Option("--actor", help="Identifier of the submitter."),
    ] = "author",
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
) -> None:
    """Validate and submit an overlay YAML; waits for explicit approval before running."""
    try:
        orch = _build_orchestrator(config, runs_dir)
        record = orch.submit_overlay(job_id, overlay, actor=actor)
    except (
        KeyError,
        ConfigError,
        OSError,
        OverlayValidationError,
        OverlayTransitionError,
        RuntimeError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Overlay ID: {record.overlay_id}")
    typer.echo(f"Job ID: {record.job_id}")
    typer.echo(f"State: {record.state}")
    typer.echo(f"Hash: {record.overlay_hash}")


@app.command("approve")
def cmd_approve(
    overlay_id: Annotated[str, typer.Argument(help="Overlay ID to approve and rerun.")],
    actor: Annotated[
        str,
        typer.Option("--actor", help="Identifier of the approver."),
    ] = "maintainer",
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
    runner: RunnerOpt = None,
) -> None:
    """Explicitly approve an overlay and run the derived Claim through ClaimRunner."""
    try:
        orch = _build_orchestrator(config, runs_dir, runner=runner)
        record, verdict = orch.approve_overlay(overlay_id, actor=actor)
    except (
        KeyError,
        ConfigError,
        OverlayValidationError,
        OverlayTransitionError,
        RuntimeError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Overlay ID: {record.overlay_id}")
    typer.echo(f"State: {record.state}")
    if verdict is not None:
        typer.echo(f"Verdict: {verdict.verdict.value} ({verdict.reason_code.value})")
    if record.verdict_path:
        typer.echo(f"Verdict file: {record.verdict_path}")


@app.command("reject")
def cmd_reject(
    overlay_id: Annotated[str, typer.Argument(help="Overlay ID to reject.")],
    actor: Annotated[
        str,
        typer.Option("--actor", help="Identifier of the reviewer."),
    ] = "maintainer",
    reason: Annotated[
        str,
        typer.Option("--reason", help="Optional reason for rejecting the overlay."),
    ] = "",
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
) -> None:
    """Reject a submitted overlay without invoking ClaimRunner."""
    try:
        orch = _build_orchestrator(config, runs_dir)
        record = orch.reject_overlay(overlay_id, actor=actor, reason=reason)
    except (KeyError, ConfigError, OverlayTransitionError, RuntimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Overlay ID: {record.overlay_id}")
    typer.echo(f"State: {record.state}")


@app.command("events")
def cmd_events(
    job_id: Annotated[str, typer.Argument(help="Existing job ID.")],
    since_seq: Annotated[
        int | None,
        typer.Option("--since-seq", help="Only print events with seq greater than this value."),
    ] = None,
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
) -> None:
    """Print recorded per-job run events from runs/<job_id>/events.jsonl."""
    try:
        orch = _build_orchestrator(config, runs_dir)
        job = orch.store.require_job(job_id)
    except (KeyError, ConfigError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    events = read_run_events(job.artifacts.events_path, since_seq=since_seq)
    if not events:
        typer.echo("No events recorded.")
        return

    for event in events:
        payload_json = json.dumps(event.get("payload"), sort_keys=False)
        typer.echo(
            f"#{event.get('seq')} [{event.get('ts')}] {event.get('type')} "
            f"claim={event.get('claim_id')} {payload_json}"
        )


@app.command("eval")
def cmd_eval(
    cases_dir: Annotated[
        Path,
        typer.Option("--cases-dir", help="Directory containing BenchmarkCase YAML files."),
    ] = Path("benchmark/cases"),
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", help="Directory for eval_report.json and eval_report.md."),
    ] = Path("runs/eval"),
    limit: Annotated[
        int | None,
        typer.Option("--limit", help="Optional maximum number of benchmark cases to run."),
    ] = None,
    self_test: Annotated[
        bool,
        typer.Option(
            "--self-test/--use-registry-runner",
            help="Use fixture-backed self-test runner (default) or registered ClaimRunner.",
        ),
    ] = True,
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
    runner: RunnerOpt = None,
) -> None:
    """Run the benchmark evaluation harness and write JSON and Markdown reports."""
    try:
        orch = _build_orchestrator(config, runs_dir, runner=runner)
        report = run_evaluation(
            cases_dir,
            runner=None if self_test else orch.runner,
            run_config=None if self_test else orch.settings.run_config,
            self_test=self_test,
            limit=limit,
            output_dir=output_dir,
            runs_dir=orch.settings.runs_dir,
        )
    except (BenchmarkLoadError, ConfigError, RuntimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if report.disclaimer:
        typer.echo(report.disclaimer)

    m = report.metrics

    def _fmt(value: float | str, *, pct: bool = False) -> str:
        if isinstance(value, str):
            return value
        return f"{value * 100.0:.1f}%" if pct else f"{value:.4f}"

    typer.echo(f"Cases attempted: {m.counts['attempted_total']}")
    typer.echo(
        f"True Mismatch Recall: {_fmt(m.true_mismatch_recall, pct=True)} "
        f"({m.counts['expected_mismatch_hit']}/{m.counts['expected_mismatch_total']})"
    )
    typer.echo(
        f"False Alarm Rate: {_fmt(m.false_alarm_rate, pct=True)} "
        f"({m.counts['valid_control_false_alarm']}/{m.counts['valid_control_total']})"
    )
    typer.echo(
        f"Build Recovery Rate: {_fmt(m.build_recovery_rate, pct=True)} "
        f"({m.counts['clean_executed']}/{m.counts['attempted_total']})"
    )
    typer.echo(f"Mean Cost / Claim (USD): {_fmt(m.mean_cost_usd)}")
    typer.echo(f"Mean Runtime / Claim (s): {_fmt(m.mean_wall_s)}")
    typer.echo(f"Report JSON: {output_dir / 'eval_report.json'}")
    typer.echo(f"Report MD: {output_dir / 'eval_report.md'}")


@app.command("all")
def cmd_all(
    arxiv_url: Annotated[
        str | None,
        typer.Argument(help="Public arXiv abs or pdf URL."),
    ] = None,
    pdf: PdfOpt = None,
    arxiv_id: ArxivIdOpt = None,
    repo_url: RepoUrlOpt = None,
    confirm_public: ConfirmPublicOpt = False,
    execute: Annotated[
        bool,
        typer.Option("--execute", help="Approve and execute Stage 2 and Stage 3."),
    ] = False,
    config: ConfigOpt = None,
    runs_dir: RunsDirOpt = None,
    runner: RunnerOpt = None,
) -> None:
    """Run extract, and with --execute approve, run, and report all artifacts."""
    try:
        orch = _build_orchestrator(config, runs_dir, runner=runner)
        job = _create_job_from_inputs(
            orch,
            arxiv_url=arxiv_url,
            pdf=pdf,
            arxiv_id=arxiv_id,
            repo_url=repo_url,
            confirm_public=confirm_public,
        )
        claims_file = orch.extract_job(job.job_id)
    except (
        InvalidInputURLError,
        PdfIntakeError,
        PublicConfirmationRequiredError,
        ConfigError,
        BudgetExceededError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if not execute:
        typer.echo(str(job.artifacts.root))
        typer.echo("State: AWAITING_APPROVAL (pass --execute to approve and run)")
        typer.echo(format_approval_summary(claims_file))
        return

    try:
        orch.approve_job(job.job_id, approved_by="cli:--execute")
        orch.run_job(job.job_id, execute=True)
        orch.report_job(job.job_id)
    except (
        ConfigError,
        ApprovalRequiredError,
        BudgetExceededError,
        InvalidTransitionError,
        RuntimeError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(str(job.artifacts.root))
