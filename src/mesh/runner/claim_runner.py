# Stage 2 · Sandbox runner · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Stage 2 ClaimRunner implementation wrapping checkout, envdetect, sandbox, and judge."""

from __future__ import annotations

import dataclasses
import inspect
import logging
import platform
import re
import shutil
import tempfile
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from mesh.contracts import (
    Claim,
    EnvSnapshot,
    ReasonCode,
    RepoRef,
    RunConfig,
    RunRecord,
    Verdict,
    VerdictKind,
)
from mesh.judge import (
    DEFAULT_REGEX_TIMEOUT_SECONDS,
    JUDGE_VERSION,
    ClassificationResult,
    ToleranceConfig,
    classify_failure,
    evaluate_tolerance,
    normalise_to_reported_scale,
    parse_output_spec,
)
from mesh.runner.checkout import (
    CheckoutError,
    CheckoutResult,
    CheckoutTimeoutError,
    RepoNotFoundError,
    checkout_repo,
    force_rmtree,
)
from mesh.runner.envdetect import InstallPlan, detect_env
from mesh.runner.sandbox import (
    ArtifactSpec,
    DisallowedArtifactUrlError,
    PhaseAFailedError,
    ResourceLimits,
    SandboxConfig,
    SandboxError,
    SandboxResult,
    UnsupportedEnvironmentError,
    run_in_sandbox,
)

logger = logging.getLogger(__name__)

_SEGMENT_SANITIZE_RE = re.compile(r"[^A-Za-z0-9._-]+")


class _UnsetType:
    """Sentinel type distinguishing omitted repo from explicit repo=None."""

    def __repr__(self) -> str:
        return "<UNSET>"


_UNSET = _UnsetType()


class RunnerNotConfiguredError(RuntimeError):
    """Raised when SandboxClaimRunner.run() is called before job configuration."""


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _sanitize_segment(raw: str, fallback: str) -> str:
    cleaned = _SEGMENT_SANITIZE_RE.sub("_", raw).strip("._")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned


def _parse_pip_freeze(lines: Sequence[str]) -> dict[str, str]:
    packages: dict[str, str] = {}
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "==" in line:
            name, version = line.split("==", 1)
            if name.strip():
                packages[name.strip()] = version.strip()
        elif " @ " in line:
            name, ref = line.split(" @ ", 1)
            if name.strip():
                packages[name.strip()] = ref.strip()
    return packages


def _artifact_url_to_spec(raw_url: str) -> ArtifactSpec:
    if raw_url.startswith("hf://"):
        remainder = raw_url[len("hf://") :].lstrip("/")
        parts = remainder.split("/", 2)
        if len(parts) == 3 and all(parts):
            owner, repo_name, relpath = parts
            https_url = f"https://huggingface.co/{owner}/{repo_name}/resolve/main/{relpath}"
            filename = unquote(relpath.rsplit("/", 1)[-1])
            return ArtifactSpec(url=https_url, filename=filename)
        raise DisallowedArtifactUrlError(f"Invalid hf:// artifact URI: {raw_url!r}")
    parsed = urlsplit(raw_url)
    leaf = unquote(parsed.path.rsplit("/", 1)[-1]) if parsed.path else None
    return ArtifactSpec(url=raw_url, filename=leaf or None)


def _accepts_kwarg(fn: Callable[..., Any], name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == name and param.kind in {
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        }:
            return True
    return False


def _read_text_safe(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def _ensure_log_in_run_dir(
    source_path: Path | None,
    dest_path: Path,
) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if source_path is not None and source_path.is_file():
        if source_path.resolve() != dest_path.resolve():
            shutil.copyfile(source_path, dest_path)
        return dest_path
    if not dest_path.exists():
        dest_path.write_text("", encoding="utf-8")
    return dest_path


class SandboxClaimRunner:
    """Stage 2 ClaimRunner orchestrating checkout, envdetect, sandbox, and judge."""

    def __init__(
        self,
        event_sink: Any = None,
        repo: RepoRef | _UnsetType | None = _UNSET,
        job_id: str | None = None,
        runs_root: Path | str | None = None,
        sandbox_config: SandboxConfig | None = None,
        *,
        checkout_fn: Callable[..., CheckoutResult] = checkout_repo,
        detect_env_fn: Callable[[str | Path], InstallPlan] = detect_env,
        sandbox_fn: Callable[..., SandboxResult] = run_in_sandbox,
        regex_timeout_seconds: float = DEFAULT_REGEX_TIMEOUT_SECONDS,
        sample_interval_seconds: float = 2.0,
    ) -> None:
        self._event_sink = event_sink
        self._repo: RepoRef | _UnsetType | None = repo
        self._job_id: str | None = job_id
        self._runs_root: Path | None = Path(runs_root) if runs_root is not None else None
        self._sandbox_config = sandbox_config
        self._checkout_fn = checkout_fn
        self._detect_env_fn = detect_env_fn
        self._sandbox_fn = sandbox_fn
        self._regex_timeout_seconds = regex_timeout_seconds
        self._sample_interval_seconds = sample_interval_seconds
        self._added_dependencies: tuple[str, ...] = ()
        self._seq = 0
        self._seq_lock = threading.Lock()

    def configure_job(
        self,
        repo: RepoRef | None,
        job_id: str,
        runs_root: Path | str,
        *,
        added_dependencies: Sequence[str] = (),
    ) -> None:
        """Bind repository metadata, job_id, runs_root, and optional added dependencies."""
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("job_id must be a non-empty string")
        if not str(runs_root).strip():
            raise ValueError("runs_root must be a non-empty path")
        self._repo = repo
        self._job_id = job_id
        self._runs_root = Path(runs_root)
        self._added_dependencies = tuple(
            dep.strip() for dep in added_dependencies if isinstance(dep, str) and dep.strip()
        )

    def _emit_event(self, event_type: str, claim_id: str, payload: dict[str, Any]) -> None:
        if self._event_sink is None:
            return
        with self._seq_lock:
            self._seq += 1
            seq = self._seq
        event: dict[str, Any] = {
            "seq": seq,
            "ts": _utc_now_iso(),
            "type": event_type,
            "claim_id": claim_id,
            "payload": dict(payload),
        }
        try:
            self._event_sink.emit(event)
        except Exception as exc:
            logger.warning("Event sink emit() raised %s: %s", type(exc).__name__, exc)

    def _emit_verdict_ready(self, verdict: Verdict) -> Verdict:
        self._emit_event(
            "verdict_ready",
            verdict.claim_id,
            {
                "verdict": verdict.verdict.value,
                "reason_code": verdict.reason_code.value,
            },
        )
        return Verdict.model_validate(verdict.model_dump())

    def _build_sandbox_config(
        self,
        run_config: RunConfig,
        runs_root: Path,
        seed: int,
        *,
        claim_timeout_s: int | None = None,
    ) -> SandboxConfig:
        base = self._sandbox_config or SandboxConfig()
        mem_bytes = run_config.max_mem_mb * 1024 * 1024
        nano_cpus = max(1, round(run_config.max_cpus * 1_000_000_000))
        effective_timeout_s = float(
            run_config.timeout_s
            if claim_timeout_s is None
            else min(claim_timeout_s, run_config.timeout_s)
        )
        return SandboxConfig(
            runs_root=runs_root,
            timeout_seconds=effective_timeout_s,
            phase_a_timeout_seconds=base.phase_a_timeout_seconds,
            max_output_bytes=base.max_output_bytes,
            resources=ResourceLimits(
                pids_limit=run_config.pids_limit,
                mem_limit=mem_bytes,
                memswap_limit=mem_bytes,
                nano_cpus=nano_cpus,
            ),
            tmpfs_size=base.tmpfs_size,
            seed=seed,
            cublas_workspace_config=base.cublas_workspace_config,
            base_images=dict(base.base_images),
            proxy_image=base.proxy_image,
            external_network=base.external_network,
            extra_env=dict(base.extra_env),
            cache_dir=Path(run_config.cache_dir),
            allowlist_hosts=tuple(run_config.allowlist_hosts),
            cache_enabled=base.cache_enabled,
            cache_max_bytes=base.cache_max_bytes,
            cache_max_entries=base.cache_max_entries,
        )

    def _unconfigured_env(self, commit: str = "none") -> EnvSnapshot:
        return EnvSnapshot(
            image_digest="none",
            python=platform.python_version(),
            packages={},
            commit=commit,
        )

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict:
        """Execute a single claim in the sandbox and return a validated Verdict."""
        if isinstance(self._repo, _UnsetType) or not self._job_id or self._runs_root is None:
            raise RunnerNotConfiguredError(
                "SandboxClaimRunner requires repo, job_id, and runs_root before run() "
                "(pass them to __init__ or call configure_job())."
            )

        if not run_config.offline_phase_b:
            raise ValueError("offline_phase_b=False is disallowed; Phase B network is always none")

        repo = self._repo
        job_id = self._job_id
        runs_root = self._runs_root

        if repo is None:
            return self._emit_verdict_ready(
                Verdict(
                    schema_version=claim.schema_version,
                    claim_id=claim.claim_id,
                    verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
                    reason_code=ReasonCode.NO_REPO,
                    reported=claim.reported,
                    measured_runs=[],
                    measured_agg=None,
                    delta=None,
                    tolerance_applied=None,
                    commands_run=[],
                    runs=[],
                    env=self._unconfigured_env(commit="none"),
                    seed=None,
                    traceback=None,
                    judge_version=JUDGE_VERSION,
                )
            )

        if claim.needs.gpu:
            return self._emit_verdict_ready(
                Verdict(
                    schema_version=claim.schema_version,
                    claim_id=claim.claim_id,
                    verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
                    reason_code=ReasonCode.GPU_REQUIRED,
                    reported=claim.reported,
                    measured_runs=[],
                    measured_agg=None,
                    delta=None,
                    tolerance_applied=None,
                    commands_run=[],
                    runs=[],
                    env=self._unconfigured_env(commit=repo.commit),
                    seed=None,
                    traceback=None,
                    judge_version=JUDGE_VERSION,
                )
            )

        if any(art.strip().lower().startswith("private://") for art in claim.needs.artifacts):
            return self._emit_verdict_ready(
                Verdict(
                    schema_version=claim.schema_version,
                    claim_id=claim.claim_id,
                    verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
                    reason_code=ReasonCode.PRIVATE_DATA,
                    reported=claim.reported,
                    measured_runs=[],
                    measured_agg=None,
                    delta=None,
                    tolerance_applied=None,
                    commands_run=[],
                    runs=[],
                    env=self._unconfigured_env(commit=repo.commit),
                    seed=None,
                    traceback=None,
                    judge_version=JUDGE_VERSION,
                )
            )

        safe_job = _sanitize_segment(job_id, "job")
        safe_claim = _sanitize_segment(claim.claim_id, "claim")
        base_seed = self._sandbox_config.seed if self._sandbox_config is not None else 42
        effective_seed = claim.entry.seed if claim.entry.seed is not None else base_seed
        sandbox_cfg = self._build_sandbox_config(
            run_config,
            runs_root,
            effective_seed,
            claim_timeout_s=claim.entry.timeout_s,
        )

        n_runs = (
            1
            if (claim.entry.deterministic and claim.entry.seed is not None)
            else max(3, run_config.n_runs)
        )

        checkout_dir = Path(tempfile.mkdtemp(prefix=f"mesh-checkout-{safe_job}-"))
        try:
            try:
                checkout_res = self._checkout_fn(repo.url, repo.commit, checkout_dir)
            except CheckoutTimeoutError:
                return self._emit_verdict_ready(
                    Verdict(
                        schema_version=claim.schema_version,
                        claim_id=claim.claim_id,
                        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
                        reason_code=ReasonCode.TIMEOUT,
                        reported=claim.reported,
                        measured_runs=[],
                        measured_agg=None,
                        delta=None,
                        tolerance_applied=None,
                        commands_run=[],
                        runs=[],
                        env=self._unconfigured_env(commit=repo.commit),
                        seed=None,
                        traceback=None,
                        judge_version=JUDGE_VERSION,
                    )
                )
            except RepoNotFoundError:
                return self._emit_verdict_ready(
                    Verdict(
                        schema_version=claim.schema_version,
                        claim_id=claim.claim_id,
                        verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
                        reason_code=ReasonCode.NO_REPO,
                        reported=claim.reported,
                        measured_runs=[],
                        measured_agg=None,
                        delta=None,
                        tolerance_applied=None,
                        commands_run=[],
                        runs=[],
                        env=self._unconfigured_env(commit=repo.commit),
                        seed=None,
                        traceback=None,
                        judge_version=JUDGE_VERSION,
                    )
                )
            except CheckoutError as exc:
                return self._emit_verdict_ready(
                    Verdict(
                        schema_version=claim.schema_version,
                        claim_id=claim.claim_id,
                        verdict=VerdictKind.BUILD_FAILED,
                        reason_code=ReasonCode.RUNTIME_ERROR,
                        reported=claim.reported,
                        measured_runs=[],
                        measured_agg=None,
                        delta=None,
                        tolerance_applied=None,
                        commands_run=[],
                        runs=[],
                        env=self._unconfigured_env(commit=repo.commit),
                        seed=None,
                        traceback=str(exc),
                        judge_version=JUDGE_VERSION,
                    )
                )

            install_plan = self._detect_env_fn(checkout_res.repo_dir)
            if self._added_dependencies:
                declared_names = {
                    re.sub(r"[-_.]+", "-", m.group(1)).lower()
                    for dep in install_plan.dependencies
                    if (m := re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", dep))
                }
                conflicts = [
                    spec
                    for spec in self._added_dependencies
                    if (m := re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec))
                    and re.sub(r"[-_.]+", "-", m.group(1)).lower() in declared_names
                ]
                if conflicts:
                    return self._emit_verdict_ready(
                        Verdict(
                            schema_version=claim.schema_version,
                            claim_id=claim.claim_id,
                            verdict=VerdictKind.BUILD_FAILED,
                            reason_code=ReasonCode.DEP_INSTALL_FAILED,
                            reported=claim.reported,
                            measured_runs=[],
                            measured_agg=None,
                            delta=None,
                            tolerance_applied=None,
                            commands_run=[list(cmd) for cmd in install_plan.install_commands],
                            runs=[],
                            env=EnvSnapshot(
                                image_digest=install_plan.base_image or "none",
                                python=install_plan.python_version or platform.python_version(),
                                packages={},
                                commit=checkout_res.commit_sha,
                            ),
                            seed=effective_seed,
                            traceback=(
                                "Added dependency conflicts with declared package(s): "
                                + ", ".join(conflicts)
                            ),
                            judge_version=JUDGE_VERSION,
                        )
                    )
                install_plan = dataclasses.replace(
                    install_plan,
                    added_dependencies=self._added_dependencies,
                )

            try:
                artifact_specs = tuple(_artifact_url_to_spec(u) for u in claim.needs.artifacts)
            except DisallowedArtifactUrlError as exc:
                return self._emit_verdict_ready(
                    Verdict(
                        schema_version=claim.schema_version,
                        claim_id=claim.claim_id,
                        verdict=VerdictKind.BUILD_FAILED,
                        reason_code=ReasonCode.DEP_INSTALL_FAILED,
                        reported=claim.reported,
                        measured_runs=[],
                        measured_agg=None,
                        delta=None,
                        tolerance_applied=None,
                        commands_run=[list(cmd) for cmd in install_plan.install_commands],
                        runs=[],
                        env=EnvSnapshot(
                            image_digest=install_plan.base_image or "none",
                            python=install_plan.python_version or platform.python_version(),
                            packages={},
                            commit=checkout_res.commit_sha,
                        ),
                        seed=effective_seed,
                        traceback=str(exc),
                        judge_version=JUDGE_VERSION,
                    )
                )

            def _sandbox_event_callback(event_type: str, payload: dict[str, Any]) -> None:
                self._emit_event(event_type, claim.claim_id, payload)

            commands_run: list[list[str]] = [list(cmd) for cmd in install_plan.install_commands]
            run_records: list[RunRecord] = []
            measured_runs: list[float] = []
            any_in_band = False
            first_failure: ClassificationResult | None = None

            env_snapshot = EnvSnapshot(
                image_digest=install_plan.base_image or "none",
                python=install_plan.python_version or platform.python_version(),
                packages={},
                commit=checkout_res.commit_sha,
            )

            tol_cfg = ToleranceConfig(
                mode=claim.tolerance.mode.value,
                value=claim.tolerance.value,
                exact=(claim.tolerance.value == 0.0),
            )

            for attempt in range(n_runs):
                run_dir = runs_root / safe_job / "runs" / safe_claim / str(attempt)
                run_dir.mkdir(parents=True, exist_ok=True)
                attempt_argv = list(claim.entry.argv)

                sandbox_kwargs: dict[str, Any] = {
                    "job_id": safe_job,
                    "claim": safe_claim,
                    "attempt": attempt,
                    "artifacts": artifact_specs,
                    "config": sandbox_cfg,
                    "install_plan": install_plan,
                }
                if _accepts_kwarg(self._sandbox_fn, "event_callback"):
                    sandbox_kwargs["event_callback"] = _sandbox_event_callback
                if _accepts_kwarg(self._sandbox_fn, "sample_interval_seconds"):
                    sandbox_kwargs["sample_interval_seconds"] = self._sample_interval_seconds
                if _accepts_kwarg(self._sandbox_fn, "repo_revision"):
                    sandbox_kwargs["repo_revision"] = checkout_res.commit_sha
                if _accepts_kwarg(self._sandbox_fn, "repo_source"):
                    sandbox_kwargs["repo_source"] = repo.url

                try:
                    result = self._sandbox_fn(
                        checkout_res.repo_dir,
                        attempt_argv,
                        **sandbox_kwargs,
                    )
                except PhaseAFailedError as exc:
                    pa_stdout = _read_text_safe(exc.stdout_path)
                    pa_stderr = _read_text_safe(exc.stderr_path)
                    dest_pa_stdout = _ensure_log_in_run_dir(
                        exc.stdout_path, run_dir / "phase_a_stdout.txt"
                    )
                    dest_pa_stderr = _ensure_log_in_run_dir(
                        exc.stderr_path, run_dir / "phase_a_stderr.txt"
                    )
                    log_path = dest_pa_stderr if pa_stderr.strip() else dest_pa_stdout
                    peak_mem = (
                        round(exc.peak_memory_bytes / (1024 * 1024), 3)
                        if exc.peak_memory_bytes is not None
                        else 0.0
                    )
                    run_records.append(
                        RunRecord(
                            exit_code=exc.exit_code,
                            wall_s=max(0.0, float(exc.wall_time_seconds)),
                            peak_mem_mb=max(0.0, peak_mem),
                            log_uri=log_path.as_posix(),
                        )
                    )
                    cls = classify_failure(
                        exit_code=exc.exit_code,
                        stdout=pa_stdout,
                        stderr=pa_stderr or str(exc),
                        timed_out=exc.timed_out,
                        output_limit_exceeded=exc.output_limit_exceeded,
                        phase="A_install",
                        metric_parsed=False,
                    )
                    if first_failure is None:
                        first_failure = cls
                    continue
                except (UnsupportedEnvironmentError, SandboxError) as exc:
                    err_log = run_dir / "stderr.txt"
                    err_log.write_text(str(exc), encoding="utf-8")
                    run_records.append(
                        RunRecord(
                            exit_code=1,
                            wall_s=0.0,
                            peak_mem_mb=0.0,
                            log_uri=err_log.as_posix(),
                        )
                    )
                    cls = classify_failure(
                        exit_code=1,
                        stdout="",
                        stderr=str(exc),
                        phase="A_install",
                        metric_parsed=False,
                    )
                    if first_failure is None:
                        first_failure = cls
                    continue

                if attempt_argv not in commands_run:
                    commands_run.append(attempt_argv)

                stdout_path = _ensure_log_in_run_dir(result.stdout_path, run_dir / "stdout.txt")
                stderr_path = _ensure_log_in_run_dir(result.stderr_path, run_dir / "stderr.txt")
                stdout_text = _read_text_safe(stdout_path)
                stderr_text = _read_text_safe(stderr_path)

                packages = _parse_pip_freeze(result.pip_freeze)
                digest = (
                    result.image_digest
                    or result.install_plan.base_image
                    or result.plan.phase_a_config.image
                    or "none"
                )
                py_ver = result.install_plan.python_version or platform.python_version()
                env_snapshot = EnvSnapshot(
                    image_digest=digest,
                    python=py_ver,
                    packages=packages,
                    commit=checkout_res.commit_sha,
                )

                peak_mem_mb = (
                    round(result.peak_memory_bytes / (1024 * 1024), 3)
                    if result.peak_memory_bytes is not None
                    else 0.0
                )
                is_failure_exit = (
                    result.timed_out
                    or result.oom_killed
                    or result.output_limit_exceeded
                    or result.exit_code != 0
                )
                chosen_log = (
                    stderr_path if (is_failure_exit and stderr_text.strip()) else stdout_path
                )
                run_records.append(
                    RunRecord(
                        exit_code=result.exit_code,
                        wall_s=max(0.0, float(result.wall_time_seconds)),
                        peak_mem_mb=max(0.0, peak_mem_mb),
                        log_uri=chosen_log.as_posix(),
                    )
                )

                if is_failure_exit:
                    cls = classify_failure(
                        exit_code=result.exit_code,
                        stdout=stdout_text,
                        stderr=stderr_text,
                        timed_out=result.timed_out,
                        oom_killed=result.oom_killed,
                        output_limit_exceeded=result.output_limit_exceeded,
                        phase="B_run",
                        metric_parsed=False,
                    )
                    if first_failure is None:
                        first_failure = cls
                    continue

                raw_occ: Any = getattr(claim.entry.output, "occurrence", None)
                occ_arg = "only" if raw_occ is None else str(getattr(raw_occ, "value", raw_occ))
                parse_res = parse_output_spec(
                    claim.entry.output,
                    stdout_text,
                    occurrence=occ_arg,  # type: ignore[arg-type]
                    regex_timeout_seconds=self._regex_timeout_seconds,
                )
                is_ambiguous = bool(
                    parse_res.reason and "ambiguous match" in parse_res.reason.lower()
                )
                if (
                    not parse_res.is_found
                    and not is_ambiguous
                    and parse_res.status == "not_found"
                    and stderr_text.strip()
                ):
                    stderr_parse = parse_output_spec(
                        claim.entry.output,
                        stderr_text,
                        occurrence=occ_arg,  # type: ignore[arg-type]
                        regex_timeout_seconds=self._regex_timeout_seconds,
                    )
                    stderr_ambiguous = bool(
                        stderr_parse.reason and "ambiguous match" in stderr_parse.reason.lower()
                    )
                    if stderr_parse.is_found or stderr_ambiguous:
                        parse_res = stderr_parse

                if not parse_res.is_found or parse_res.value is None:
                    cls = classify_failure(
                        exit_code=result.exit_code,
                        stdout=stdout_text,
                        stderr=stderr_text,
                        phase="B_run",
                        metric_parsed=False,
                    )
                    if (
                        cls.traceback is None
                        and parse_res.reason
                        and "ambiguous match" in parse_res.reason.lower()
                    ):
                        cls = ClassificationResult(
                            verdict=cls.verdict,
                            reason_code=cls.reason_code,
                            traceback=parse_res.reason,
                        )
                    if first_failure is None:
                        first_failure = cls
                    continue

                norm = normalise_to_reported_scale(parse_res.value, claim.reported)
                measured_runs.append(norm.value)

                single_tol = evaluate_tolerance(
                    claim.reported,
                    [norm.value],
                    reported_resolution=claim.reported_resolution,
                    tolerance=tol_cfg,
                )
                if single_tol.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE.value:
                    any_in_band = True

            if any_in_band:
                agg_tol = evaluate_tolerance(
                    claim.reported,
                    measured_runs,
                    reported_resolution=claim.reported_resolution,
                    tolerance=tol_cfg,
                )
                return self._emit_verdict_ready(
                    Verdict(
                        schema_version=claim.schema_version,
                        claim_id=claim.claim_id,
                        verdict=VerdictKind.MATCH_WITHIN_TOLERANCE,
                        reason_code=ReasonCode(agg_tol.reason),
                        reported=claim.reported,
                        measured_runs=list(measured_runs),
                        measured_agg=agg_tol.measured_agg,
                        delta=agg_tol.delta,
                        tolerance_applied=claim.tolerance,
                        commands_run=commands_run,
                        runs=run_records,
                        env=env_snapshot,
                        seed=effective_seed,
                        traceback=None,
                        judge_version=JUDGE_VERSION,
                    )
                )

            if first_failure is not None:
                return self._emit_verdict_ready(
                    Verdict(
                        schema_version=claim.schema_version,
                        claim_id=claim.claim_id,
                        verdict=first_failure.verdict,
                        reason_code=first_failure.reason_code,
                        reported=claim.reported,
                        measured_runs=[],
                        measured_agg=None,
                        delta=None,
                        tolerance_applied=None,
                        commands_run=commands_run,
                        runs=run_records,
                        env=env_snapshot,
                        seed=effective_seed,
                        traceback=first_failure.traceback,
                        judge_version=JUDGE_VERSION,
                    )
                )

            agg_tol = evaluate_tolerance(
                claim.reported,
                measured_runs,
                reported_resolution=claim.reported_resolution,
                tolerance=tol_cfg,
            )
            return self._emit_verdict_ready(
                Verdict(
                    schema_version=claim.schema_version,
                    claim_id=claim.claim_id,
                    verdict=VerdictKind.MISMATCH,
                    reason_code=ReasonCode.OUTSIDE_BAND,
                    reported=claim.reported,
                    measured_runs=list(measured_runs),
                    measured_agg=agg_tol.measured_agg,
                    delta=agg_tol.delta,
                    tolerance_applied=claim.tolerance,
                    commands_run=commands_run,
                    runs=run_records,
                    env=env_snapshot,
                    seed=effective_seed,
                    traceback=None,
                    judge_version=JUDGE_VERSION,
                )
            )
        finally:
            force_rmtree(checkout_dir)
