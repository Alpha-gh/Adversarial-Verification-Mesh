"""Lazy zero-argument factories for real pipeline stages used by the stage registry.

This module is intentionally NOT imported at package import time so stub mode
remains completely offline with zero dependency on live API keys.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, cast

from mesh.orchestrator.settings import ConfigError, MeshSettings, load_settings

logger = logging.getLogger(__name__)

DEFAULT_MAX_SCRIPT_FILES = 5
DEFAULT_MAX_SCRIPT_BYTES = 64 * 1024

LLMMode = Literal["live", "record", "replay"]

_VALID_LLM_MODES = frozenset({"live", "record", "replay"})


def _resolve_llm_mode(
    explicit_mode: LLMMode | None,
    env: Mapping[str, str],
) -> LLMMode:
    if explicit_mode is not None:
        return explicit_mode
    raw = env.get("MESH_LLM_MODE", "live").strip().lower()
    if not raw:
        return "live"
    if raw not in _VALID_LLM_MODES:
        msg = f"Invalid MESH_LLM_MODE={raw!r}. Expected 'live', 'record', or 'replay'."
        raise ConfigError(msg)
    return cast(LLMMode, raw)


def _resolve_cassette_path(
    explicit_path: Path | None,
    env: Mapping[str, str],
) -> Path | None:
    if explicit_path is not None:
        return explicit_path
    raw = env.get("MESH_LLM_CASSETTE", "").strip()
    return Path(raw) if raw else None


def build_extractor(
    *,
    settings: MeshSettings | None = None,
    env: Mapping[str, str] | None = None,
    fetcher: Any = None,
    recon_client: Any = None,
    llm_client: Any = None,
    pdf_inspector: Any = None,
    mode: LLMMode | None = None,
    cassette_path: Path | None = None,
    model: str | None = None,
) -> Any:
    """Build the real Stage 1 ``ArxivClaimExtractor`` from settings and env vars.

    Callable with zero arguments so ``load_stage`` can construct it directly via
    ``MESH_EXTRACTOR=mesh.orchestrator.real_stages:build_extractor``.

    Never reads, logs, prints, or stores API key values; only checks presence
    when ``llm_client`` is not supplied and ``mode`` is ``"live"`` or ``"record"``.
    """
    from mesh.extractor.extractor import ArxivClaimExtractor, ExtractorSettings
    from mesh.ingest.fetcher import ArxivFetcher, FetchError
    from mesh.ingest.github_recon import (
        _README_PY_PATH_RE,
        GitHubRateLimitError,
        GitHubReconClient,
    )
    from mesh.ingest.models import ParsedGitHubRepo, ScriptFile
    from mesh.llm.errors import LLMConfigError
    from mesh.llm.gemini import GeminiLLMClient
    from mesh.llm.models import DEFAULT_GEMINI_API_KEY_ENV, DEFAULT_GEMINI_MODEL_ENV, LLMSettings

    class _ScriptSafeGitHubReconClient(GitHubReconClient):
        """GitHubReconClient that stops optional script fetching cleanly on rate limits."""

        def _fetch_script_contents(
            self,
            parsed: ParsedGitHubRepo,
            commit_sha: str,
            script_paths: Sequence[str],
            readme: str,
        ) -> tuple[ScriptFile, ...]:
            if not self._include_script_contents or self._max_script_files <= 0:
                return ()
            script_set = set(script_paths)
            prioritized: list[str] = []
            for match in _README_PY_PATH_RE.finditer(readme):
                cand = match.group(1).lstrip("./")
                if cand in script_set and cand not in prioritized:
                    prioritized.append(cand)
            for rel_path in script_paths:
                if rel_path.endswith(".py") and rel_path not in prioritized:
                    prioritized.append(rel_path)

            fetched: list[ScriptFile] = []
            for rel_path in prioritized[: self._max_script_files]:
                try:
                    content = self._fetch_requirement_file_content(
                        parsed,
                        rel_path,
                        commit_sha,
                        max_bytes=self._max_script_bytes,
                    )
                except (GitHubRateLimitError, FetchError) as exc:
                    logger.warning(
                        "Stopping optional script fetch for %s at %s: %s",
                        parsed.slug,
                        rel_path,
                        exc,
                    )
                    break
                if content:
                    fetched.append(ScriptFile(path=rel_path, content=content))
            return tuple(fetched)

    source_env = env if env is not None else os.environ
    active_settings = settings if settings is not None else load_settings(env=source_env)
    cache_dir = Path(active_settings.run_config.cache_dir)

    active_llm = llm_client
    if active_llm is None:
        resolved_mode = _resolve_llm_mode(mode, source_env)
        resolved_model = (model or "").strip() or source_env.get(
            DEFAULT_GEMINI_MODEL_ENV, ""
        ).strip()
        if not resolved_model:
            msg = (
                f"Missing {DEFAULT_GEMINI_MODEL_ENV}. Set the {DEFAULT_GEMINI_MODEL_ENV} "
                "environment variable before using the real Stage 1 extractor."
            )
            raise ConfigError(msg)

        if resolved_mode in {"live", "record"}:
            has_key = bool(source_env.get(DEFAULT_GEMINI_API_KEY_ENV, "").strip())
            if not has_key:
                msg = (
                    f"Missing {DEFAULT_GEMINI_API_KEY_ENV}. Set the {DEFAULT_GEMINI_API_KEY_ENV} "
                    "environment variable before using the real Stage 1 extractor "
                    "(or set MESH_LLM_MODE=replay with MESH_LLM_CASSETTE for offline replay)."
                )
                raise ConfigError(msg)

        resolved_cassette = _resolve_cassette_path(cassette_path, source_env)
        llm_settings = LLMSettings(
            model=resolved_model,
            cache_dir=cache_dir / "llm",
            cassette_path=resolved_cassette,
            mode=resolved_mode,
            max_tokens=active_settings.budgets.max_llm_tokens,
        )
        try:
            active_llm = GeminiLLMClient(llm_settings)
        except LLMConfigError as exc:
            raise ConfigError(str(exc)) from exc

    active_fetcher = fetcher if fetcher is not None else ArxivFetcher(cache_dir / "arxiv")
    active_recon = (
        recon_client
        if recon_client is not None
        else _ScriptSafeGitHubReconClient(
            fetch_script_contents=True,
            max_script_files=DEFAULT_MAX_SCRIPT_FILES,
            max_script_bytes=DEFAULT_MAX_SCRIPT_BYTES,
        )
    )
    extractor_settings = ExtractorSettings(max_claims=active_settings.budgets.max_claims)

    kwargs: dict[str, Any] = {
        "fetcher": active_fetcher,
        "recon_client": active_recon,
        "llm_client": active_llm,
        "settings": extractor_settings,
    }
    if pdf_inspector is not None:
        kwargs["pdf_inspector"] = pdf_inspector

    return ArxivClaimExtractor(**kwargs)
