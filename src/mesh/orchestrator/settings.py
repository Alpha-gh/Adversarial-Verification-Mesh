"""Settings loading and dynamic stage registry."""

from __future__ import annotations

import importlib
import inspect
import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from mesh.contracts import RunConfig

DEFAULT_ALLOWLIST_HOSTS = [
    "pypi.org",
    "files.pythonhosted.org",
    "huggingface.co",
    "github.com",
]

DEFAULT_EXTRACTOR_SPEC = "mesh.orchestrator.stubs:FakeClaimExtractor"
REAL_EXTRACTOR_SPEC = "mesh.orchestrator.real_stages:build_extractor"
DEFAULT_RUNNER_SPEC = "mesh.orchestrator.stubs:FakeClaimRunner"
REAL_RUNNER_SPEC = "mesh.runner:SandboxClaimRunner"
DEFAULT_REPORTER_SPEC = "mesh.reporter:MeshReporter"

EXTRACTOR_ALIASES: dict[str, str] = {
    "stub": DEFAULT_EXTRACTOR_SPEC,
    "real": REAL_EXTRACTOR_SPEC,
}

RUNNER_ALIASES: dict[str, str] = {
    "stub": DEFAULT_RUNNER_SPEC,
    "sandbox": REAL_RUNNER_SPEC,
    "real": REAL_RUNNER_SPEC,
}

T = TypeVar("T")


class ConfigError(ValueError):
    """Raised when configuration or a stage registry entry is invalid."""


class StageRegistry(BaseModel):
    """Import specs ('module.path:ClassName') for the three pipeline stages."""

    model_config = ConfigDict(extra="forbid")

    extractor: str = DEFAULT_EXTRACTOR_SPEC
    runner: str = DEFAULT_RUNNER_SPEC
    reporter: str = DEFAULT_REPORTER_SPEC


class BudgetSettings(BaseModel):
    """Per-job resource and cost budgets."""

    model_config = ConfigDict(extra="forbid")

    max_claims: int = Field(default=3, ge=1)
    max_wall_s: float = Field(default=1800.0, ge=0.0)
    max_llm_tokens: int = Field(default=100_000, ge=0)


class WorkerSettings(BaseModel):
    """Concurrency limits for the orchestrator worker loop."""

    model_config = ConfigDict(extra="forbid")

    max_concurrency: int = Field(default=2, ge=1)


class PdfSettings(BaseModel):
    """Limits applied to untrusted PDF uploads during intake."""

    model_config = ConfigDict(extra="forbid")

    max_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    max_pages: int = Field(default=200, ge=1)
    parse_timeout_s: float = Field(default=15.0, gt=0.0)


def _default_run_config() -> RunConfig:
    return RunConfig(
        timeout_s=600,
        n_runs=1,
        cache_dir=".mesh-cache",
        max_cpus=2.0,
        max_mem_mb=4096,
        pids_limit=256,
        allowlist_hosts=list(DEFAULT_ALLOWLIST_HOSTS),
        offline_phase_b=True,
    )


DEFAULT_CORS_ORIGINS = ["http://localhost:5173"]


class ApiSettings(BaseModel):
    """Feature flags, retention policy, and CORS settings for the HTTP API."""

    model_config = ConfigDict(extra="forbid")

    execute_enabled: bool = True
    upload_enabled: bool = True
    retention_days: int = Field(default=30, ge=1)
    cors_origins: list[str] = Field(default_factory=lambda: list(DEFAULT_CORS_ORIGINS))
    llm_cost_cap_usd: float = Field(default=1.0, ge=0.0)
    max_repo_file_bytes: int = Field(default=128 * 1024, gt=0)
    benchmark_report_path: Path | None = None


class MeshSettings(BaseModel):
    """Top-level configuration for the orchestrator, CLI, and API."""

    model_config = ConfigDict(extra="forbid")

    runs_dir: Path = Path("runs")
    db_path: Path | None = None
    stages: StageRegistry = Field(default_factory=StageRegistry)
    budgets: BudgetSettings = Field(default_factory=BudgetSettings)
    worker: WorkerSettings = Field(default_factory=WorkerSettings)
    pdf: PdfSettings = Field(default_factory=PdfSettings)
    api: ApiSettings = Field(default_factory=ApiSettings)
    run_config: RunConfig = Field(default_factory=_default_run_config)

    @property
    def resolved_db_path(self) -> Path:
        """Return explicit db_path or default to <runs_dir>/mesh.db."""
        return self.db_path if self.db_path is not None else self.runs_dir / "mesh.db"


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        msg = f"Config file not found: {path}"
        raise ConfigError(msg)
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        msg = f"Invalid TOML in {path}: {exc}"
        raise ConfigError(msg) from exc
    if not isinstance(data, dict):
        msg = f"Config file must contain a TOML table: {path}"
        raise ConfigError(msg)
    return data


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def resolve_extractor_spec(spec_or_alias: str) -> str:
    """Resolve extractor shorthand aliases ('stub', 'real') to import specs."""
    cleaned = spec_or_alias.strip()
    return EXTRACTOR_ALIASES.get(cleaned.lower(), cleaned)


def resolve_runner_spec(spec_or_alias: str) -> str:
    """Resolve runner shorthand aliases ('stub', 'sandbox', 'real') to import specs."""
    cleaned = spec_or_alias.strip()
    return RUNNER_ALIASES.get(cleaned.lower(), cleaned)


def classify_runner_kind(spec_or_alias: str) -> str:
    """Classify a runner import spec or alias as 'stub', 'sandbox', or 'custom'."""
    resolved = resolve_runner_spec(spec_or_alias)
    if resolved == DEFAULT_RUNNER_SPEC:
        return "stub"
    if resolved == REAL_RUNNER_SPEC:
        return "sandbox"
    return "custom"


def check_docker_available() -> None:
    """Verify the Docker daemon is reachable for the real SandboxClaimRunner."""
    try:
        import docker  # lazy import so offline tests never touch Docker
    except ImportError as exc:
        msg = (
            f"Real runner ({REAL_RUNNER_SPEC}) requires the 'docker' package, "
            "but it is not installed."
        )
        raise ConfigError(msg) from exc

    try:
        client = docker.from_env()
        try:
            client.ping()
        finally:
            client.close()
    except Exception as exc:
        msg = (
            f"Real runner ({REAL_RUNNER_SPEC}) requires Docker, but Docker is unavailable: "
            f"{exc}. Start Docker or pass --runner stub."
        )
        raise ConfigError(msg) from exc


def _apply_env_overrides(data: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    merged = _deep_merge({}, data)

    def _set_nested(section: str, key: str, value: Any) -> None:
        sec = merged.setdefault(section, {})
        if not isinstance(sec, dict):
            sec = {}
            merged[section] = sec
        sec[key] = value

    if "MESH_RUNS_DIR" in env:
        merged["runs_dir"] = env["MESH_RUNS_DIR"]
    if "MESH_DB_PATH" in env:
        merged["db_path"] = env["MESH_DB_PATH"]

    if "MESH_EXTRACTOR" in env:
        _set_nested("stages", "extractor", resolve_extractor_spec(env["MESH_EXTRACTOR"]))
    if "MESH_RUNNER" in env:
        _set_nested("stages", "runner", resolve_runner_spec(env["MESH_RUNNER"]))
    if "MESH_REPORTER" in env:
        _set_nested("stages", "reporter", env["MESH_REPORTER"])

    if "MESH_MAX_CLAIMS" in env:
        _set_nested("budgets", "max_claims", int(env["MESH_MAX_CLAIMS"]))
    if "MESH_MAX_WALL_S" in env:
        _set_nested("budgets", "max_wall_s", float(env["MESH_MAX_WALL_S"]))
    if "MESH_MAX_LLM_TOKENS" in env:
        _set_nested("budgets", "max_llm_tokens", int(env["MESH_MAX_LLM_TOKENS"]))

    if "MESH_MAX_CONCURRENCY" in env:
        _set_nested("worker", "max_concurrency", int(env["MESH_MAX_CONCURRENCY"]))

    if "MESH_PDF_MAX_BYTES" in env:
        _set_nested("pdf", "max_bytes", int(env["MESH_PDF_MAX_BYTES"]))
    if "MESH_PDF_MAX_PAGES" in env:
        _set_nested("pdf", "max_pages", int(env["MESH_PDF_MAX_PAGES"]))
    if "MESH_PDF_PARSE_TIMEOUT_S" in env:
        _set_nested("pdf", "parse_timeout_s", float(env["MESH_PDF_PARSE_TIMEOUT_S"]))

    if "MESH_CLAIM_TIMEOUT_S" in env:
        _set_nested("run_config", "timeout_s", int(env["MESH_CLAIM_TIMEOUT_S"]))
    if "MESH_N_RUNS" in env:
        _set_nested("run_config", "n_runs", int(env["MESH_N_RUNS"]))
    if "MESH_CACHE_DIR" in env:
        _set_nested("run_config", "cache_dir", env["MESH_CACHE_DIR"])

    if "MESH_API_EXECUTE_ENABLED" in env:
        _set_nested(
            "api",
            "execute_enabled",
            env["MESH_API_EXECUTE_ENABLED"].strip().lower() in {"1", "true", "yes", "on"},
        )
    if "MESH_API_UPLOAD_ENABLED" in env:
        _set_nested(
            "api",
            "upload_enabled",
            env["MESH_API_UPLOAD_ENABLED"].strip().lower() in {"1", "true", "yes", "on"},
        )
    if "MESH_API_RETENTION_DAYS" in env:
        _set_nested("api", "retention_days", int(env["MESH_API_RETENTION_DAYS"]))
    if "MESH_API_CORS_ORIGINS" in env:
        origins = [o.strip() for o in env["MESH_API_CORS_ORIGINS"].split(",") if o.strip()]
        _set_nested("api", "cors_origins", origins)
    if "MESH_LLM_COST_CAP_USD" in env:
        _set_nested("api", "llm_cost_cap_usd", float(env["MESH_LLM_COST_CAP_USD"]))
    if "MESH_API_MAX_REPO_FILE_BYTES" in env:
        _set_nested("api", "max_repo_file_bytes", int(env["MESH_API_MAX_REPO_FILE_BYTES"]))
    if env.get("MESH_BENCHMARK_REPORT_PATH"):
        _set_nested("api", "benchmark_report_path", env["MESH_BENCHMARK_REPORT_PATH"])

    return merged


def load_settings(
    config_path: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> MeshSettings:
    """Load settings from defaults, optional TOML file, and MESH_* environment variables."""
    source_env = env if env is not None else os.environ
    toml_path = config_path
    if toml_path is None and "MESH_CONFIG" in source_env and source_env["MESH_CONFIG"]:
        toml_path = Path(source_env["MESH_CONFIG"])

    raw: dict[str, Any] = {}
    if toml_path is not None:
        raw = _load_toml(toml_path)

    merged = _apply_env_overrides(raw, source_env)
    if isinstance(merged.get("run_config"), dict):
        merged["run_config"] = _deep_merge(
            _default_run_config().model_dump(),
            merged["run_config"],
        )
    stages_sec = merged.get("stages")
    if isinstance(stages_sec, dict):
        if isinstance(stages_sec.get("extractor"), str):
            stages_sec["extractor"] = resolve_extractor_spec(stages_sec["extractor"])
        if isinstance(stages_sec.get("runner"), str):
            stages_sec["runner"] = resolve_runner_spec(stages_sec["runner"])
    try:
        return MeshSettings.model_validate(merged)
    except Exception as exc:
        msg = f"Invalid mesh settings: {exc}"
        raise ConfigError(msg) from exc


def _callable_accepts_event_sink(target: Any) -> bool:
    try:
        sig = inspect.signature(target)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == "event_sink" and param.kind in {
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        }:
            return True
    return False


def load_stage(
    spec: str,
    expected_protocol: type[T],
    *,
    event_sink: Any = None,
) -> T:
    """Dynamically load a stage implementation from 'module.path:AttrName'.

    When event_sink is provided and the target callable accepts an event_sink keyword
    argument (or **kwargs), it is passed at construction time.
    """
    if ":" not in spec:
        msg = f"Stage spec must be 'module.path:AttrName', got: {spec!r}"
        raise ConfigError(msg)
    module_name, attr_name = spec.split(":", 1)
    if not module_name or not attr_name:
        msg = f"Stage spec must be 'module.path:AttrName', got: {spec!r}"
        raise ConfigError(msg)

    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        msg = f"Could not import stage module {module_name!r} for spec {spec!r}: {exc}"
        raise ConfigError(msg) from exc

    target = getattr(module, attr_name, None)
    if target is None:
        msg = f"Stage attribute {attr_name!r} not found in module {module_name!r}"
        raise ConfigError(msg)

    if callable(target):
        try:
            if event_sink is not None and _callable_accepts_event_sink(target):
                instance = target(event_sink=event_sink)
            else:
                instance = target()
        except TypeError as exc:
            hint = ""
            if spec == "mesh.extractor.extractor:ArxivClaimExtractor":
                hint = f" Use {REAL_EXTRACTOR_SPEC!r} instead."
            msg = f"Failed to construct stage {spec!r}: {exc}.{hint}"
            raise ConfigError(msg) from exc
    else:
        instance = target

    if not isinstance(instance, expected_protocol):
        msg = (
            f"Loaded stage {spec!r} ({type(instance).__name__}) does not implement "
            f"{expected_protocol.__name__}"
        )
        raise ConfigError(msg)
    return instance
