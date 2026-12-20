"""Provider-neutral data models and LLMClient Protocol."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

LLMMode = Literal["live", "record", "replay"]

DEFAULT_GEMINI_MODEL_ENV = "GEMINI_MODEL"
DEFAULT_GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
DEFAULT_MAX_TOKENS = 100_000
DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_BACKOFF_S = 1.0
DEFAULT_MAX_BACKOFF_S = 16.0
DEFAULT_TIMEOUT_S = 60.0


@dataclass(frozen=True)
class ModelPricing:
    """Per-million-token pricing used for cost accounting and cost caps."""

    input_per_million: float = 0.0
    output_per_million: float = 0.0

    def compute_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        """Compute USD cost for a single call."""
        in_cost = (max(0, prompt_tokens) / 1_000_000.0) * max(0.0, self.input_per_million)
        out_cost = (max(0, completion_tokens) / 1_000_000.0) * max(0.0, self.output_per_million)
        return in_cost + out_cost


@dataclass(frozen=True)
class LLMSettings:
    """Runtime settings for an LLM client instance (never holds API keys)."""

    model: str | None = None
    model_env_var: str = DEFAULT_GEMINI_MODEL_ENV
    api_key_env_var: str = DEFAULT_GEMINI_API_KEY_ENV
    cache_dir: Path | None = None
    cassette_path: Path | None = None
    mode: LLMMode = "live"
    max_tokens: int | None = DEFAULT_MAX_TOKENS
    max_cost: float | None = None
    price_table: Mapping[str, ModelPricing] = field(default_factory=dict)
    max_retries: int = DEFAULT_MAX_RETRIES
    base_backoff_s: float = DEFAULT_BASE_BACKOFF_S
    max_backoff_s: float = DEFAULT_MAX_BACKOFF_S
    timeout_s: float = DEFAULT_TIMEOUT_S


@dataclass(frozen=True)
class PromptTemplate:
    """Versioned prompt text loaded from ``src/mesh/llm/prompts/``."""

    name: str
    version: str
    text: str
    sha256: str


@dataclass(frozen=True)
class LLMRequest:
    """Provider-neutral structured JSON generation request.

    SECURITY: Untrusted external text (paper text, tables, README contents) must be
    placed ONLY in ``user_prompt``, never in ``system_instruction``.
    """

    user_prompt: str
    response_schema: Mapping[str, Any]
    system_instruction: str = ""
    prompt_name: str | None = None
    prompt_version: str | None = None
    source_hash: str | None = None


@dataclass(frozen=True)
class LLMUsage:
    """Token and cost telemetry for a single LLM request."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost: float = 0.0


@dataclass(frozen=True)
class LLMResponse:
    """Validated structured JSON response returned by an ``LLMClient``."""

    model: str
    prompt_hash: str
    data: Any
    raw_text: str
    usage: LLMUsage
    from_cache: bool = False
    from_cassette: bool = False
    prompt_name: str | None = None
    prompt_version: str | None = None


@dataclass(frozen=True)
class UsageSummary:
    """Per-job aggregate usage summary aligned with ``ClaimsFile.extraction_trace``."""

    model: str
    prompt_hash: str
    tokens: int
    cost: float
    prompt_tokens: int
    completion_tokens: int
    live_calls: int
    cached_calls: int
    replayed_calls: int

    def to_extraction_trace_dict(self) -> dict[str, Any]:
        """Return fields matching frozen ``mesh.contracts.models.ExtractionTrace``."""
        return {
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "tokens": self.tokens,
            "cost": self.cost,
        }


@runtime_checkable
class LLMClient(Protocol):
    """Provider-neutral interface for cached, budgeted, structured-JSON LLM calls."""

    @property
    def model(self) -> str: ...

    def generate_json(self, request: LLMRequest) -> LLMResponse: ...

    def usage_summary(self) -> UsageSummary: ...
