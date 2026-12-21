"""Exception hierarchy for the provider-neutral LLM layer."""

from __future__ import annotations


class LLMError(RuntimeError):
    """Base error for all LLM client failures."""


class LLMConfigError(LLMError):
    """Raised when LLM configuration is missing or invalid (e.g. no model set)."""


class LLMAuthError(LLMError):
    """Raised when API authentication fails or a required API key is missing."""


class LLMRateLimitError(LLMError):
    """Raised when HTTP 429 rate-limit retries are exhausted."""


class InvalidLLMOutputError(LLMError):
    """Raised when the model returns empty/blocked/truncated or non-JSON output."""


class SchemaValidationError(InvalidLLMOutputError):
    """Raised when parsed JSON output fails the caller-supplied JSON schema."""


class BudgetExceededError(LLMError):
    """Base error raised before a call when a per-job budget cap is reached."""


class TokenCapExceededError(BudgetExceededError):
    """Raised before a call when the per-job token cap is reached or exceeded."""


class CostCapExceededError(BudgetExceededError):
    """Raised before a call when the per-job cost cap is reached or exceeded."""


class CassetteMissError(LLMError):
    """Raised in replay mode when no recorded cassette entry matches the request."""
