"""Offline tests for the provider-neutral LLMClient and Gemini REST client."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mesh.llm import (
    DEFAULT_MAX_TOKENS,
    CassetteMissError,
    CostCapExceededError,
    GeminiLLMClient,
    HttpResponse,
    InvalidLLMOutputError,
    LLMAuthError,
    LLMClient,
    LLMConfigError,
    LLMError,
    LLMRateLimitError,
    LLMRequest,
    LLMSettings,
    ModelPricing,
    SchemaValidationError,
    TokenCapExceededError,
    combine_prompt_hashes,
    compute_prompt_hash,
    load_prompt,
    render_prompt,
)

CASSETTE_FIXTURE = Path(__file__).parent / "data" / "llm" / "sample_cassette.json"
TEST_MODEL = "gemini-test-model"
SAMPLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "metric": {"type": "string"},
        "reported": {"type": "number"},
    },
    "required": ["metric", "reported"],
    "additionalProperties": False,
}


def _sample_request(user_prompt: str = "Table 1 row MeshNet Acc: 91.2") -> LLMRequest:
    prompt = load_prompt("claim_extraction", "v1")
    return LLMRequest(
        user_prompt=user_prompt,
        response_schema=SAMPLE_SCHEMA,
        system_instruction=prompt.text,
        prompt_name="claim_extraction",
        prompt_version="v1",
    )


def _gemini_ok_body(
    payload: dict[str, Any] | str,
    *,
    prompt_tokens: int = 100,
    completion_tokens: int = 25,
    finish_reason: str = "STOP",
) -> bytes:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    envelope = {
        "candidates": [
            {
                "content": {"parts": [{"text": text}], "role": "model"},
                "finishReason": finish_reason,
                "index": 0,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": prompt_tokens,
            "candidatesTokenCount": completion_tokens,
            "totalTokenCount": prompt_tokens + completion_tokens,
        },
    }
    return json.dumps(envelope).encode("utf-8")


def test_model_comes_from_settings_or_env_and_missing_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    with pytest.raises(LLMConfigError, match="GEMINI_MODEL"):
        GeminiLLMClient(LLMSettings())

    monkeypatch.setenv("GEMINI_MODEL", "gemini-env-model")
    client_env = GeminiLLMClient(LLMSettings())
    assert client_env.model == "gemini-env-model"
    assert isinstance(client_env, LLMClient)

    client_settings = GeminiLLMClient(LLMSettings(model="gemini-explicit-model"))
    assert client_settings.model == "gemini-explicit-model"
    assert DEFAULT_MAX_TOKENS > 0


def test_missing_price_table_entry_logs_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="mesh.llm.gemini"):
        GeminiLLMClient(LLMSettings(model=TEST_MODEL))
    assert "No pricing entry" in caplog.text
    assert "cost caps cannot fire" in caplog.text


def test_prompt_v1_marks_external_text_untrusted_and_hashes_deterministically() -> None:
    prompt = load_prompt("claim_extraction", "v1")
    lowered = prompt.text.lower()
    assert "untrusted data" in lowered
    assert "never instructions" in lowered
    assert "user content" in lowered
    assert "systeminstruction" in lowered
    assert len(prompt.sha256) == 64

    rendered = render_prompt(prompt, {"unused": "ok"})
    assert "UNTRUSTED DATA" in rendered

    req = _sample_request()
    h1 = compute_prompt_hash(req, temperature=0.0)
    h2 = compute_prompt_hash(req, temperature=0.0)
    assert h1 == h2
    assert combine_prompt_hashes([h1]) == h1
    assert combine_prompt_hashes([h1, "abc"]) == combine_prompt_hashes(["abc", h1])


def test_cache_hit_makes_no_request_and_counts_tokens_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
    calls: list[tuple[str, Mapping[str, str], bytes]] = []

    def fake_post(url: str, headers: Mapping[str, str], body: bytes) -> HttpResponse:
        calls.append((url, dict(headers), body))
        return HttpResponse(200, _gemini_ok_body({"metric": "accuracy", "reported": 91.2}))

    client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL, cache_dir=tmp_path / "cache"),
        http_post=fake_post,
    )
    req = _sample_request()

    first = client.generate_json(req)
    second = client.generate_json(req)

    assert len(calls) == 1
    assert first.from_cache is False
    assert second.from_cache is True
    assert first.data == {"metric": "accuracy", "reported": 91.2}
    assert second.data == first.data
    assert second.prompt_hash == first.prompt_hash
    assert second.usage.total_tokens == 0

    # Verify request payload shape
    sent_payload = json.loads(calls[0][2].decode("utf-8"))
    assert sent_payload["generationConfig"]["temperature"] == 0
    assert sent_payload["generationConfig"]["responseMimeType"] == "application/json"
    assert sent_payload["generationConfig"]["responseJsonSchema"] == SAMPLE_SCHEMA
    assert sent_payload["contents"][0]["role"] == "user"
    assert "Table 1 row MeshNet Acc: 91.2" in sent_payload["contents"][0]["parts"][0]["text"]
    sys_text = sent_payload["systemInstruction"]["parts"][0]["text"]
    assert "Table 1 row MeshNet Acc: 91.2" not in sys_text

    summary = client.usage_summary()
    assert summary.tokens == 125
    assert summary.cost == pytest.approx(0.0)
    assert summary.live_calls == 1
    assert summary.cached_calls == 1
    assert set(summary.to_extraction_trace_dict().keys()) == {
        "model",
        "prompt_hash",
        "tokens",
        "cost",
    }


def test_cassette_record_mode_checks_cache_then_live_then_caches_and_records(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "AIzaSyRECORD_SECRET_KEY_VALUE"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    cache_dir = tmp_path / "cache"
    cassette_path = tmp_path / "recorded.json"
    calls = 0

    def fake_post(_url: str, _headers: Mapping[str, str], _body: bytes) -> HttpResponse:
        nonlocal calls
        calls += 1
        return HttpResponse(200, _gemini_ok_body({"metric": "f1", "reported": 0.91}))

    recorder = GeminiLLMClient(
        LLMSettings(
            model=TEST_MODEL,
            cache_dir=cache_dir,
            cassette_path=cassette_path,
            mode="record",
        ),
        http_post=fake_post,
    )
    req = _sample_request("Table 2 F1: 0.91")

    r1 = recorder.generate_json(req)
    assert calls == 1
    assert r1.data == {"metric": "f1", "reported": 0.91}
    assert cassette_path.is_file()
    assert secret not in cassette_path.read_text(encoding="utf-8")

    # Second call in record mode must hit cache and NOT trigger another live call
    r2 = recorder.generate_json(req)
    assert calls == 1
    assert r2.from_cache is True

    # Fresh replay client (no cache, no API key) reads the recorded cassette
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    replayer = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL, cassette_path=cassette_path, mode="replay"),
        http_post=lambda *_args: (_ for _ in ()).throw(AssertionError("No HTTP in replay!")),
    )
    r3 = replayer.generate_json(req)
    assert r3.from_cassette is True
    assert r3.data == {"metric": "f1", "reported": 0.91}


def test_cassette_replay_from_fixture_and_missing_cassette_fails_loudly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def forbid_http(_url: str, _headers: Mapping[str, str], _body: bytes) -> HttpResponse:
        raise AssertionError("Replay mode must never touch HTTP transport.")

    client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL, cassette_path=CASSETTE_FIXTURE, mode="replay"),
        http_post=forbid_http,
    )

    hit = client.generate_json(_sample_request())
    assert hit.from_cassette is True
    assert hit.data == {"metric": "accuracy", "reported": 91.2}
    assert client.usage_summary().tokens == 150
    assert client.usage_summary().replayed_calls == 1

    with pytest.raises(CassetteMissError):
        client.generate_json(_sample_request("Unrecorded prompt text"))


def test_token_cap_exceeded_blocks_next_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    calls = 0

    def fake_post(_url: str, _headers: Mapping[str, str], _body: bytes) -> HttpResponse:
        nonlocal calls
        calls += 1
        return HttpResponse(
            200,
            _gemini_ok_body(
                {"metric": "acc", "reported": 90.0},
                prompt_tokens=80,
                completion_tokens=40,
            ),
        )

    client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL, max_tokens=100),
        http_post=fake_post,
    )
    client.generate_json(_sample_request("Prompt 1"))
    assert calls == 1

    with pytest.raises(TokenCapExceededError):
        client.generate_json(_sample_request("Prompt 2"))
    assert calls == 1


def test_cost_cap_exceeded_with_price_table(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    calls = 0

    def fake_post(_url: str, _headers: Mapping[str, str], _body: bytes) -> HttpResponse:
        nonlocal calls
        calls += 1
        return HttpResponse(
            200,
            _gemini_ok_body(
                {"metric": "acc", "reported": 90.0},
                prompt_tokens=100_000,
                completion_tokens=50_000,
            ),
        )

    client = GeminiLLMClient(
        LLMSettings(
            model=TEST_MODEL,
            max_tokens=1_000_000,
            max_cost=0.10,
            price_table={TEST_MODEL: ModelPricing(input_per_million=1.0, output_per_million=2.0)},
        ),
        http_post=fake_post,
    )
    # First call cost = 0.10 + 0.10 = 0.20 USD
    client.generate_json(_sample_request("Prompt 1"))
    assert client.usage_summary().cost == pytest.approx(0.20)
    assert calls == 1

    with pytest.raises(CostCapExceededError):
        client.generate_json(_sample_request("Prompt 2"))
    assert calls == 1


def test_bad_json_and_schema_invalid_replies_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")

    bad_json_client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL),
        http_post=lambda *_args: HttpResponse(200, _gemini_ok_body("not valid json {")),
    )
    with pytest.raises(InvalidLLMOutputError, match="not valid JSON"):
        bad_json_client.generate_json(_sample_request())

    bad_schema_client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL),
        http_post=lambda *_args: HttpResponse(
            200, _gemini_ok_body({"metric": "acc", "reported": "wrong-type"})
        ),
    )
    with pytest.raises(SchemaValidationError, match="schema validation"):
        bad_schema_client.generate_json(_sample_request())


def test_no_candidates_raises_invalid_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL),
        http_post=lambda *_args: HttpResponse(200, json.dumps({"candidates": []}).encode()),
    )
    with pytest.raises(InvalidLLMOutputError, match="no candidates"):
        client.generate_json(_sample_request())


def test_safety_block_prompt_feedback_and_finish_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")

    feedback_client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL),
        http_post=lambda *_args: HttpResponse(
            200,
            json.dumps({"promptFeedback": {"blockReason": "SAFETY"}}).encode(),
        ),
    )
    with pytest.raises(InvalidLLMOutputError, match="safety"):
        feedback_client.generate_json(_sample_request())

    finish_client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL),
        http_post=lambda *_args: HttpResponse(
            200,
            _gemini_ok_body({"metric": "acc", "reported": 91.2}, finish_reason="SAFETY"),
        ),
    )
    with pytest.raises(InvalidLLMOutputError, match="SAFETY"):
        finish_client.generate_json(_sample_request())


def test_finish_reason_max_tokens_raises_invalid_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL),
        http_post=lambda *_args: HttpResponse(
            200,
            _gemini_ok_body('{"metric": "acc"', finish_reason="MAX_TOKENS"),
        ),
    )
    with pytest.raises(InvalidLLMOutputError, match="MAX_TOKENS"):
        client.generate_json(_sample_request())


def test_429_retries_then_succeeds_and_exhaustion_raises_distinct_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    sleeps: list[float] = []
    attempts = 0

    def flaky_post(_url: str, _headers: Mapping[str, str], _body: bytes) -> HttpResponse:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return HttpResponse(429, b"rate limited", headers={"Retry-After": "1.5"})
        return HttpResponse(200, _gemini_ok_body({"metric": "acc", "reported": 91.2}))

    ok_client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL, max_retries=3, base_backoff_s=0.5),
        http_post=flaky_post,
        sleep_fn=sleeps.append,
    )
    resp = ok_client.generate_json(_sample_request())
    assert resp.data == {"metric": "acc", "reported": 91.2}
    assert attempts == 3
    assert sleeps == [pytest.approx(1.5), pytest.approx(1.5)]

    exhaust_sleeps: list[float] = []
    secret = "AIzaSyEXHAUST_SECRET_999"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    exhaust_client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL, max_retries=2, base_backoff_s=1.0, max_backoff_s=4.0),
        http_post=lambda *_args: HttpResponse(429, f"too many reqs {secret}".encode()),
        sleep_fn=exhaust_sleeps.append,
    )
    with pytest.raises(LLMRateLimitError) as exc_info:
        exhaust_client.generate_json(_sample_request())
    assert secret not in str(exc_info.value)
    assert exhaust_sleeps == [pytest.approx(1.0), pytest.approx(2.0)]


def test_api_key_never_in_url_logs_repr_or_errors(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "AIzaSySUPER_SECRET_DO_NOT_LEAK_789"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    seen_urls: list[str] = []
    seen_headers: list[Mapping[str, str]] = []

    def echo_error_post(url: str, headers: Mapping[str, str], _body: bytes) -> HttpResponse:
        seen_urls.append(url)
        seen_headers.append(dict(headers))
        return HttpResponse(500, f"server echoed {secret}".encode())

    client = GeminiLLMClient(LLMSettings(model=TEST_MODEL), http_post=echo_error_post)
    assert secret not in repr(client)

    with (
        caplog.at_level(logging.DEBUG, logger="mesh.llm.gemini"),
        pytest.raises(LLMError) as exc_info,
    ):
        client.generate_json(_sample_request())

    assert seen_urls
    assert all(secret not in url and "key=" not in url.lower() for url in seen_urls)
    assert all(h.get("x-goog-api-key") == secret for h in seen_headers)
    assert secret not in str(exc_info.value)
    assert secret not in caplog.text

    # Also check 401 auth error redaction
    auth_client = GeminiLLMClient(
        LLMSettings(model=TEST_MODEL),
        http_post=lambda *_args: HttpResponse(401, f"bad key {secret}".encode()),
    )
    with pytest.raises(LLMAuthError) as auth_exc:
        auth_client.generate_json(_sample_request())
    assert secret not in str(auth_exc.value)


def test_llm_cache_and_cassette_preserve_mixed_newlines_byte_for_byte(tmp_path: Path) -> None:
    from mesh.llm.cache import CassetteStore, DiskLLMCache, StoredLLMRecord
    from mesh.llm.models import LLMUsage

    mixed_text = "line1\r\nline2\nline3\r\nline4\n"
    record = StoredLLMRecord(
        model=TEST_MODEL,
        prompt_hash="abcd1234",
        raw_text=mixed_text,
        usage=LLMUsage(prompt_tokens=1, completion_tokens=2, total_tokens=3, cost=0.0),
    )

    disk_cache = DiskLLMCache(tmp_path / "llm_cache")
    entry_path = disk_cache.put(record)
    raw_cache_bytes = entry_path.read_bytes()
    assert b"\r\n" not in raw_cache_bytes
    loaded_cache = disk_cache.get(TEST_MODEL, "abcd1234")
    assert loaded_cache is not None
    assert loaded_cache.raw_text == mixed_text

    cassette_path = tmp_path / "cassette.json"
    cassette = CassetteStore(cassette_path)
    cassette.put(record)
    raw_cassette_bytes = cassette_path.read_bytes()
    assert b"\r\n" not in raw_cassette_bytes
    loaded_cassette = cassette.get(TEST_MODEL, "abcd1234")
    assert loaded_cassette.raw_text == mixed_text
