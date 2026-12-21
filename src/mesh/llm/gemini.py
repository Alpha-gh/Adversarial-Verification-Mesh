"""Google Gemini REST API implementation of ``LLMClient`` using stdlib urllib."""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import jsonschema

from mesh.llm.cache import CassetteStore, DiskLLMCache, StoredLLMRecord
from mesh.llm.errors import (
    CassetteMissError,
    CostCapExceededError,
    InvalidLLMOutputError,
    LLMAuthError,
    LLMConfigError,
    LLMError,
    LLMRateLimitError,
    SchemaValidationError,
    TokenCapExceededError,
)
from mesh.llm.models import (
    LLMRequest,
    LLMResponse,
    LLMSettings,
    LLMUsage,
    ModelPricing,
    UsageSummary,
)
from mesh.llm.prompts import combine_prompt_hashes, compute_prompt_hash

GEMINI_API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_SAFETY_FINISH_REASONS = frozenset(
    {"SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"}
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HttpResponse:
    """Minimal HTTP response wrapper for injectable offline transports."""

    status_code: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


HttpPostFn = Callable[[str, Mapping[str, str], bytes], HttpResponse]


def _redact(text: str, secret: str) -> str:
    if secret:
        return text.replace(secret, "[REDACTED]")
    return text


def _get_header_ci(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def _default_http_post(
    url: str,
    headers: Mapping[str, str],
    body: bytes,
    *,
    timeout_s: float = 60.0,
) -> HttpResponse:
    req = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            resp_headers = {k: v for k, v in resp.headers.items()}
            return HttpResponse(
                status_code=int(resp.status),
                body=resp.read(),
                headers=resp_headers,
            )
    except urllib.error.HTTPError as exc:
        resp_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
        err_body = exc.read() if exc.fp is not None else b""
        return HttpResponse(
            status_code=int(exc.code),
            body=err_body,
            headers=resp_headers,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        msg = f"Gemini API request failed: {exc}"
        raise LLMError(msg) from exc


def _build_gemini_endpoint(model: str) -> str:
    quoted_model = urllib.parse.quote(model, safe="")
    return f"{GEMINI_API_BASE_URL}/{quoted_model}:generateContent"


def _build_gemini_payload(request: LLMRequest) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": request.user_prompt}],
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
            "responseJsonSchema": dict(request.response_schema),
        },
    }
    if request.system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": request.system_instruction}]}
    return payload


def _parse_gemini_response_body(body: bytes, *, secret: str) -> tuple[str, int, int, int]:
    """Extract text and token counts from a Gemini ``generateContent`` JSON response."""
    try:
        payload = json.loads(body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        msg = _redact(f"Gemini returned invalid JSON envelope: {exc}", secret)
        raise InvalidLLMOutputError(msg) from None

    if not isinstance(payload, dict):
        raise InvalidLLMOutputError("Gemini response envelope must be a JSON object.")

    prompt_feedback = payload.get("promptFeedback")
    if isinstance(prompt_feedback, dict):
        block_reason = prompt_feedback.get("blockReason")
        if block_reason:
            msg = f"Gemini prompt blocked by safety filter (blockReason={block_reason!r})."
            raise InvalidLLMOutputError(msg)

    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise InvalidLLMOutputError("Gemini response contained no candidates.")

    candidate = candidates[0]
    if not isinstance(candidate, dict):
        raise InvalidLLMOutputError("Gemini response candidate must be an object.")

    finish_reason = candidate.get("finishReason")
    if isinstance(finish_reason, str):
        upper_reason = finish_reason.upper()
        if upper_reason in _SAFETY_FINISH_REASONS:
            msg = f"Gemini response blocked (finishReason={finish_reason!r})."
            raise InvalidLLMOutputError(msg)
        if upper_reason == "MAX_TOKENS":
            msg = "Gemini response truncated (finishReason='MAX_TOKENS')."
            raise InvalidLLMOutputError(msg)

    content = candidate.get("content")
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list) or not parts:
        raise InvalidLLMOutputError("Gemini candidate contained no content parts.")

    text_chunks = [
        str(part["text"])
        for part in parts
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    ]
    raw_text = "".join(text_chunks).strip()
    if not raw_text:
        raise InvalidLLMOutputError("Gemini candidate contained empty text output.")

    usage_raw = payload.get("usageMetadata")
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    if isinstance(usage_raw, dict):
        prompt_tokens = int(usage_raw.get("promptTokenCount") or 0)
        completion_tokens = int(usage_raw.get("candidatesTokenCount") or 0)
        total_raw = usage_raw.get("totalTokenCount")
        total_tokens = (
            int(total_raw) if total_raw is not None else prompt_tokens + completion_tokens
        )

    return raw_text, prompt_tokens, completion_tokens, total_tokens


def _parse_and_validate_json(raw_text: str, schema: Mapping[str, Any]) -> Any:
    """Parse model output as JSON and validate against the caller-supplied JSON schema."""
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        msg = f"Model output is not valid JSON: {exc}"
        raise InvalidLLMOutputError(msg) from None

    try:
        jsonschema.validate(instance=parsed, schema=dict(schema))
    except jsonschema.ValidationError as exc:
        msg = f"Model JSON output failed schema validation: {exc.message}"
        raise SchemaValidationError(msg) from None

    return parsed


def _parse_retry_after(headers: Mapping[str, str]) -> float | None:
    raw = _get_header_ci(headers, "Retry-After")
    if raw is None:
        return None
    try:
        value = float(raw.strip())
    except ValueError:
        return None
    return value if value >= 0 else None


class GeminiLLMClient:
    """Cached, budgeted, replayable Google Gemini REST API client.

    Modes:
    - ``"live"``: check disk cache -> check budget -> live HTTP -> validate -> save cache.
    - ``"record"``: check disk cache -> check budget -> live HTTP -> validate -> save cache
      and record to cassette file.
    - ``"replay"``: check disk cache -> check cassette (fails loudly with
      ``CassetteMissError`` if missing; never touches HTTP transport).

    Authentication uses ``x-goog-api-key`` HTTP header only, never query parameters.
    API keys are never stored, logged, or included in ``repr()`` or error messages.
    """

    def __init__(
        self,
        settings: LLMSettings,
        *,
        http_post: HttpPostFn | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        resolved_model = (settings.model or "").strip() or os.environ.get(
            settings.model_env_var, ""
        ).strip()
        if not resolved_model:
            msg = (
                "No LLM model configured. Set LLMSettings.model or the "
                f"{settings.model_env_var} environment variable."
            )
            raise LLMConfigError(msg)

        if settings.mode not in {"live", "record", "replay"}:
            msg = f"Invalid LLM mode: {settings.mode!r}. Expected 'live', 'record', or 'replay'."
            raise LLMConfigError(msg)

        self._settings = settings
        self._model = resolved_model
        self._http_post: HttpPostFn = http_post or (
            lambda url, headers, body: _default_http_post(
                url, headers, body, timeout_s=settings.timeout_s
            )
        )
        self._sleep_fn: Callable[[float], None] = sleep_fn or time.sleep
        self._cache = DiskLLMCache(settings.cache_dir) if settings.cache_dir is not None else None
        self._cassette = (
            CassetteStore(settings.cassette_path) if settings.cassette_path is not None else None
        )

        if self._model in settings.price_table:
            self._pricing = settings.price_table[self._model]
        else:
            self._pricing = ModelPricing(input_per_million=0.0, output_per_million=0.0)
            logger.warning(
                "No pricing entry configured for model %r; cost defaults to 0.0 so "
                "cost caps cannot fire. max_tokens (%s) is the active guard.",
                self._model,
                settings.max_tokens,
            )

        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._total_tokens = 0
        self._total_cost = 0.0
        self._live_calls = 0
        self._cached_calls = 0
        self._replayed_calls = 0
        self._prompt_hashes: list[str] = []

    def __repr__(self) -> str:
        return f"GeminiLLMClient(model={self._model!r}, mode={self._settings.mode!r})"

    @property
    def model(self) -> str:
        return self._model

    def _check_budget(self) -> None:
        max_tokens = self._settings.max_tokens
        if max_tokens is not None and self._total_tokens >= max_tokens:
            msg = (
                f"Per-job token cap exceeded before call "
                f"({self._total_tokens} >= {max_tokens})."
            )
            raise TokenCapExceededError(msg)

        max_cost = self._settings.max_cost
        if max_cost is not None and self._total_cost >= max_cost:
            msg = (
                f"Per-job cost cap exceeded before call "
                f"({self._total_cost:.6f} >= {max_cost:.6f})."
            )
            raise CostCapExceededError(msg)

    def _record_usage(
        self,
        prompt_hash: str,
        usage: LLMUsage,
        *,
        kind: str,
    ) -> None:
        self._prompt_hashes.append(prompt_hash)
        if kind == "cache":
            self._cached_calls += 1
            return
        self._prompt_tokens += usage.prompt_tokens
        self._completion_tokens += usage.completion_tokens
        self._total_tokens += usage.total_tokens
        self._total_cost += usage.cost
        if kind == "live":
            self._live_calls += 1
        elif kind == "replay":
            self._replayed_calls += 1

    def _call_live_api(self, request: LLMRequest) -> tuple[str, LLMUsage]:
        api_key = os.environ.get(self._settings.api_key_env_var, "").strip()
        if not api_key:
            msg = (
                f"Missing API key: set the {self._settings.api_key_env_var} environment "
                "variable before making live Gemini API calls."
            )
            raise LLMAuthError(msg)

        url = _build_gemini_endpoint(self._model)
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        body_bytes = json.dumps(_build_gemini_payload(request)).encode("utf-8")

        max_attempts = max(0, self._settings.max_retries) + 1
        last_rate_msg = ""

        for attempt in range(max_attempts):
            try:
                response = self._http_post(url, headers, body_bytes)
            except LLMError as exc:
                safe_msg = _redact(str(exc), api_key)
                raise LLMError(safe_msg) from None

            if response.status_code == 200:
                raw_text, p_tok, c_tok, t_tok = _parse_gemini_response_body(
                    response.body, secret=api_key
                )
                cost = self._pricing.compute_cost(p_tok, c_tok)
                return (
                    raw_text,
                    LLMUsage(
                        prompt_tokens=p_tok,
                        completion_tokens=c_tok,
                        total_tokens=t_tok,
                        cost=cost,
                    ),
                )

            if response.status_code == 429:
                retry_after = _parse_retry_after(response.headers)
                last_rate_msg = _redact(
                    f"Gemini API rate limit (HTTP 429) for model {self._model!r} "
                    f"(attempt {attempt + 1}/{max_attempts}).",
                    api_key,
                )
                if attempt + 1 < max_attempts:
                    exp_delay = self._settings.base_backoff_s * (2**attempt)
                    delay = retry_after if retry_after is not None else exp_delay
                    delay = min(delay, self._settings.max_backoff_s)
                    logger.warning("%s Retrying in %.2fs.", last_rate_msg, delay)
                    self._sleep_fn(delay)
                    continue
                raise LLMRateLimitError(last_rate_msg)

            if response.status_code in {401, 403}:
                msg = _redact(
                    f"Gemini API authentication/permission failure (HTTP {response.status_code}) "
                    f"for model {self._model!r}. Check {self._settings.api_key_env_var}.",
                    api_key,
                )
                raise LLMAuthError(msg)

            body_snippet = _redact(
                response.body.decode("utf-8", errors="replace")[:300],
                api_key,
            )
            msg = (
                f"Gemini API returned HTTP {response.status_code} for model {self._model!r}: "
                f"{body_snippet}"
            )
            raise LLMError(msg)

        raise LLMRateLimitError(last_rate_msg or "Gemini API rate limit retries exhausted.")

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        """Execute a cached, budgeted, schema-validated structured JSON LLM request."""
        prompt_hash = compute_prompt_hash(request, temperature=0.0)

        # 1. Disk cache check (applies in live, record, and replay modes).
        if self._cache is not None:
            cached = self._cache.get(self._model, prompt_hash)
            if cached is not None:
                data = _parse_and_validate_json(cached.raw_text, request.response_schema)
                self._record_usage(prompt_hash, LLMUsage(), kind="cache")
                return LLMResponse(
                    model=self._model,
                    prompt_hash=prompt_hash,
                    data=data,
                    raw_text=cached.raw_text,
                    usage=LLMUsage(),
                    from_cache=True,
                    from_cassette=False,
                    prompt_name=request.prompt_name,
                    prompt_version=request.prompt_version,
                )

        # 2. Replay mode: fail loudly if missing from cassette (never touches HTTP).
        if self._settings.mode == "replay":
            self._check_budget()
            if self._cassette is None:
                msg = (
                    f"Replay mode requires cassette_path to be configured "
                    f"(missing recording for model={self._model!r}, prompt_hash={prompt_hash!r})."
                )
                raise CassetteMissError(msg)
            recorded = self._cassette.get(self._model, prompt_hash)
            data = _parse_and_validate_json(recorded.raw_text, request.response_schema)
            cost = self._pricing.compute_cost(
                recorded.usage.prompt_tokens, recorded.usage.completion_tokens
            )
            usage = LLMUsage(
                prompt_tokens=recorded.usage.prompt_tokens,
                completion_tokens=recorded.usage.completion_tokens,
                total_tokens=recorded.usage.total_tokens,
                cost=cost,
            )
            self._record_usage(prompt_hash, usage, kind="replay")
            return LLMResponse(
                model=self._model,
                prompt_hash=prompt_hash,
                data=data,
                raw_text=recorded.raw_text,
                usage=usage,
                from_cache=False,
                from_cassette=True,
                prompt_name=request.prompt_name,
                prompt_version=request.prompt_version,
            )

        # 3. Live / record mode: check budget -> live HTTP -> validate -> cache -> record.
        self._check_budget()
        raw_text, usage = self._call_live_api(request)
        data = _parse_and_validate_json(raw_text, request.response_schema)

        record = StoredLLMRecord(
            model=self._model,
            prompt_hash=prompt_hash,
            raw_text=raw_text,
            usage=usage,
            prompt_name=request.prompt_name,
            prompt_version=request.prompt_version,
            source_hash=request.source_hash,
        )
        if self._cache is not None:
            self._cache.put(record)
        if self._settings.mode == "record" and self._cassette is not None:
            self._cassette.put(record)

        self._record_usage(prompt_hash, usage, kind="live")
        return LLMResponse(
            model=self._model,
            prompt_hash=prompt_hash,
            data=data,
            raw_text=raw_text,
            usage=usage,
            from_cache=False,
            from_cassette=False,
            prompt_name=request.prompt_name,
            prompt_version=request.prompt_version,
        )

    def delete_cache_for_source_hash(self, source_hash: str) -> int:
        """Delete cached LLM responses associated with a specific file SHA-256."""
        if self._cache is None:
            return 0
        return self._cache.delete_by_source_hash(source_hash)

    def usage_summary(self) -> UsageSummary:
        """Return aggregate per-job usage aligned with ``ClaimsFile.extraction_trace``."""
        return UsageSummary(
            model=self._model,
            prompt_hash=combine_prompt_hashes(self._prompt_hashes),
            tokens=self._total_tokens,
            cost=self._total_cost,
            prompt_tokens=self._prompt_tokens,
            completion_tokens=self._completion_tokens,
            live_calls=self._live_calls,
            cached_calls=self._cached_calls,
            replayed_calls=self._replayed_calls,
        )
