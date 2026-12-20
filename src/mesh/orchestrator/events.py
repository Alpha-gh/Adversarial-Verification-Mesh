"""Per-job run event sink writing redacted, bounded JSONL events (no mesh.runner import)."""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from mesh.orchestrator.states import redact_secrets

logger = logging.getLogger(__name__)

EVENTS_FILENAME = "events.jsonl"
MAX_PAYLOAD_BYTES = 4096
REQUIRED_EVENT_KEYS: tuple[str, ...] = ("seq", "ts", "type", "claim_id", "payload")
KNOWN_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "phase_started",
        "claim_started",
        "resource_sample",
        "verdict_ready",
        "job_failed",
    }
)

_SENSITIVE_KEY_RE = re.compile(r"(?i)(?:api_key|token|secret|password|authorization)")


@runtime_checkable
class RunEventSink(Protocol):
    """Structural sink interface matching Stage 2's emit(event) contract."""

    def emit(self, event: dict[str, Any]) -> None: ...


def _sanitize_payload(value: Any) -> Any:
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for raw_key, raw_val in value.items():
            key = str(raw_key)
            if _SENSITIVE_KEY_RE.search(key):
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = _sanitize_payload(raw_val)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_payload(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_payload(item) for item in value]
    if isinstance(value, str):
        return redact_secrets(value)
    return value


def _truncate_payload(payload: Any, *, max_bytes: int) -> Any:
    serialized = json.dumps(payload, sort_keys=False, default=str)
    encoded_len = len(serialized.encode("utf-8"))
    if encoded_len <= max_bytes:
        return payload

    preview_budget = max(0, max_bytes - 128)
    preview = serialized.encode("utf-8")[:preview_budget].decode("utf-8", errors="ignore")
    return {
        "truncated": True,
        "original_bytes": encoded_len,
        "preview": preview,
    }


def _validate_and_normalize(event: Any, *, max_payload_bytes: int) -> dict[str, Any] | None:
    if not isinstance(event, Mapping):
        logger.warning(
            "Skipping malformed run event: expected mapping, got %s", type(event).__name__
        )
        return None

    missing = [key for key in REQUIRED_EVENT_KEYS if key not in event]
    if missing:
        logger.warning("Skipping malformed run event: missing required key(s) %s", missing)
        return None

    seq = event["seq"]
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        logger.warning("Skipping malformed run event: invalid seq %r", seq)
        return None

    ts = event["ts"]
    if not isinstance(ts, str) or not ts.strip():
        logger.warning("Skipping malformed run event: invalid ts %r", ts)
        return None

    event_type = event["type"]
    if not isinstance(event_type, str) or not event_type.strip():
        logger.warning("Skipping malformed run event: invalid type %r", event_type)
        return None

    claim_id = event["claim_id"]
    if claim_id is not None and not isinstance(claim_id, str):
        logger.warning("Skipping malformed run event: invalid claim_id %r", claim_id)
        return None

    sanitized_payload = _sanitize_payload(event["payload"])
    bounded_payload = _truncate_payload(sanitized_payload, max_bytes=max_payload_bytes)

    return {
        "seq": seq,
        "ts": redact_secrets(ts),
        "type": redact_secrets(event_type),
        "claim_id": redact_secrets(claim_id) if claim_id is not None else None,
        "payload": bounded_payload,
    }


class JsonlRunEventSink:
    """Thread-safe RunEventSink appending validated events to runs/<job_id>/events.jsonl.

    Guarantees:
    - Never raises into the caller/runner.
    - Logs and skips malformed events.
    - Accepts unknown event types.
    - Truncates oversized payloads while keeping valid JSON.
    - Redacts secret keys and common token patterns.
    """

    def __init__(
        self,
        events_path: Path,
        *,
        max_payload_bytes: int = MAX_PAYLOAD_BYTES,
    ) -> None:
        self.events_path = events_path
        self._max_payload_bytes = max_payload_bytes
        self._lock = threading.Lock()

    def emit(self, event: Any) -> None:
        try:
            normalized = _validate_and_normalize(event, max_payload_bytes=self._max_payload_bytes)
            if normalized is None:
                return
            line = json.dumps(normalized, sort_keys=False, default=str) + "\n"
            with self._lock:
                self.events_path.parent.mkdir(parents=True, exist_ok=True)
                with self.events_path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
        except Exception as exc:
            logger.warning(
                "RunEventSink failed to record event to %s: %s",
                self.events_path,
                redact_secrets(str(exc)),
            )


def read_run_events(
    events_path: Path,
    *,
    since_seq: int | None = None,
) -> list[dict[str, Any]]:
    """Read recorded run events from events.jsonl, optionally filtered to seq > since_seq."""
    if not events_path.is_file():
        return []

    events: list[dict[str, Any]] = []
    for raw_line in events_path.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        try:
            parsed = json.loads(raw_line)
        except json.JSONDecodeError:
            logger.warning("Skipping corrupt line in %s", events_path)
            continue
        if not isinstance(parsed, dict):
            continue
        seq = parsed.get("seq")
        if since_seq is not None and (
            isinstance(seq, bool) or not isinstance(seq, int) or seq <= since_seq
        ):
            continue
        events.append(parsed)
    return events
