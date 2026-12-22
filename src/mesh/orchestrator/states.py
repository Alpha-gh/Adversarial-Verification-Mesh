"""Job lifecycle state machine and trace.jsonl logging."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path


class JobState(StrEnum):
    """States of a mesh verification job."""

    QUEUED = "QUEUED"
    EXTRACTING = "EXTRACTING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    RUNNING = "RUNNING"
    JUDGED = "JUDGED"
    REPORTED = "REPORTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


ALLOWED_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset({JobState.EXTRACTING, JobState.FAILED, JobState.CANCELLED}),
    JobState.EXTRACTING: frozenset(
        {JobState.AWAITING_APPROVAL, JobState.FAILED, JobState.CANCELLED}
    ),
    JobState.AWAITING_APPROVAL: frozenset({JobState.RUNNING, JobState.FAILED, JobState.CANCELLED}),
    JobState.RUNNING: frozenset({JobState.JUDGED, JobState.FAILED, JobState.CANCELLED}),
    JobState.JUDGED: frozenset({JobState.REPORTED, JobState.FAILED, JobState.CANCELLED}),
    JobState.REPORTED: frozenset(),
    JobState.FAILED: frozenset(),
    JobState.CANCELLED: frozenset(),
}

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{12,}\b"),
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-]{12,}"),
    re.compile(r"(?i)\b([A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD)\s*=\s*)[^\s,;]+"),
)


class InvalidTransitionError(RuntimeError):
    """Raised when an illegal job state transition is attempted."""


def assert_transition(current: JobState, target: JobState) -> None:
    """Validate that moving from current to target is permitted."""
    allowed = ALLOWED_TRANSITIONS[current]
    if target not in allowed:
        allowed_names = ", ".join(sorted(state.value for state in allowed)) or "none"
        msg = (
            f"Illegal job state transition: {current.value} -> {target.value} "
            f"(allowed from {current.value}: {allowed_names})"
        )
        raise InvalidTransitionError(msg)


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format ending with Z."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def redact_secrets(text: str) -> str:
    """Redact common API keys and bearer tokens before writing to logs."""
    redacted = text
    redacted = _SECRET_PATTERNS[0].sub("[REDACTED]", redacted)
    redacted = _SECRET_PATTERNS[1].sub("[REDACTED]", redacted)
    redacted = _SECRET_PATTERNS[2].sub(r"\1[REDACTED]", redacted)
    redacted = _SECRET_PATTERNS[3].sub(r"\1[REDACTED]", redacted)
    return redacted


def append_trace_event(
    trace_path: Path,
    *,
    from_state: JobState | None,
    to_state: JobState,
    detail: str = "",
) -> dict[str, str | None]:
    """Append a single transition event to trace.jsonl."""
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    event: dict[str, str | None] = {
        "timestamp": utc_now_iso(),
        "from": from_state.value if from_state is not None else None,
        "to": to_state.value,
        "detail": redact_secrets(detail),
    }
    with trace_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=False) + "\n")
    return event


def read_trace_events(trace_path: Path) -> list[dict[str, str | None]]:
    """Read all recorded trace events from trace.jsonl."""
    if not trace_path.is_file():
        return []
    events: list[dict[str, str | None]] = []
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events
