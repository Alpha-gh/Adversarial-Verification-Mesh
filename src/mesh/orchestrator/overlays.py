"""Untrusted author overlay parsing, strict validation, lifecycle, and append-only status log."""

from __future__ import annotations

import hashlib
import json
import re
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from mesh.orchestrator.states import redact_secrets, utc_now_iso

STATUS_LOG_FILENAME = "status_log.jsonl"
OVERLAY_FILENAME = "overlay.yaml"
OVERLAY_VERDICT_FILENAME = "verdict.json"

_PDF_SHA_RE = re.compile(r"sha256=([0-9a-fA-F]{12,64})")
_PIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]*==[A-Za-z0-9][A-Za-z0-9._+\-]*$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SENSITIVE_ENV_KEY_RE = re.compile(r"(?i)(?:API_KEY|TOKEN|SECRET|PASSWORD)")
_WIN_ABS_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_SHELL_CHARS = frozenset(";|&$`><(){}\n\r\x00")


class OverlayValidationError(ValueError):
    """Raised when an untrusted overlay YAML fails strict validation."""


class OverlayTransitionError(RuntimeError):
    """Raised when an illegal overlay lifecycle transition is attempted."""


class OverlayState(StrEnum):
    """Lifecycle states for an author-submitted overlay."""

    SUBMITTED = "SUBMITTED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RERUN_DONE = "RERUN_DONE"
    RERUN_FAILED = "RERUN_FAILED"


ALLOWED_OVERLAY_TRANSITIONS: dict[OverlayState, frozenset[OverlayState]] = {
    OverlayState.SUBMITTED: frozenset({OverlayState.AWAITING_APPROVAL}),
    OverlayState.AWAITING_APPROVAL: frozenset({OverlayState.APPROVED, OverlayState.REJECTED}),
    OverlayState.APPROVED: frozenset({OverlayState.RERUN_DONE, OverlayState.RERUN_FAILED}),
    OverlayState.REJECTED: frozenset(),
    OverlayState.RERUN_DONE: frozenset(),
    OverlayState.RERUN_FAILED: frozenset(),
}


def assert_overlay_transition(current: OverlayState, target: OverlayState) -> None:
    """Validate that moving an overlay from current to target state is allowed."""
    allowed = ALLOWED_OVERLAY_TRANSITIONS[current]
    if target not in allowed:
        allowed_names = ", ".join(sorted(state.value for state in allowed)) or "none"
        msg = (
            f"Illegal overlay transition: {current.value} -> {target.value} "
            f"(allowed from {current.value}: {allowed_names})"
        )
        raise OverlayTransitionError(msg)


def _validate_flag_token(token: str) -> str:
    if not token:
        msg = "extra_flags entries must not be empty."
        raise OverlayValidationError(msg)
    bad_chars = [ch for ch in token if ch in _SHELL_CHARS]
    if bad_chars:
        msg = (
            f"Rejected extra flag token {token!r}: contains disallowed shell/control "
            f"character(s) {bad_chars!r}."
        )
        raise OverlayValidationError(msg)

    # Check both the token itself and the RHS of '--flag=value'.
    candidates = [token]
    if token.startswith("-") and "=" in token:
        candidates.append(token.split("=", 1)[1])

    for candidate in candidates:
        if candidate.startswith("/") or candidate.startswith("\\\\"):
            msg = f"Rejected extra flag token {token!r}: absolute paths are not allowed."
            raise OverlayValidationError(msg)
        if _WIN_ABS_PATH_RE.match(candidate):
            msg = f"Rejected extra flag token {token!r}: absolute Windows paths are not allowed."
            raise OverlayValidationError(msg)
        normalized = candidate.replace("\\", "/")
        segments = [seg for seg in normalized.split("/") if seg]
        if ".." in segments:
            msg = f"Rejected extra flag token {token!r}: parent directory traversal is not allowed."
            raise OverlayValidationError(msg)

    return token


class OverlaySpec(BaseModel):
    """Strictly validated author overlay YAML payload."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1)
    extra_flags: list[str] = Field(default_factory=list)
    dependency_pins: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    note: str | None = None

    @field_validator("claim_id")
    @classmethod
    def _validate_claim_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            msg = "claim_id must not be blank."
            raise OverlayValidationError(msg)
        return stripped

    @field_validator("extra_flags")
    @classmethod
    def _validate_flags(cls, values: list[str]) -> list[str]:
        return [_validate_flag_token(tok) for tok in values]

    @field_validator("dependency_pins")
    @classmethod
    def _validate_pins(cls, values: list[str]) -> list[str]:
        for pin in values:
            if not _PIN_RE.match(pin):
                msg = (
                    f"Invalid dependency pin {pin!r}: expected exact 'name==version' format "
                    "with no URLs, flags, or shell operators."
                )
                raise OverlayValidationError(msg)
        return values

    @field_validator("env")
    @classmethod
    def _validate_env(cls, values: dict[str, str]) -> dict[str, str]:
        for key, val in values.items():
            if not _ENV_KEY_RE.match(key):
                msg = f"Invalid environment variable name {key!r}."
                raise OverlayValidationError(msg)
            if "\x00" in val or "\n" in val or "\r" in val:
                msg = f"Environment variable {key!r} contains disallowed control characters."
                raise OverlayValidationError(msg)
        return values


def compute_overlay_hash(raw_yaml: str) -> str:
    """Return the deterministic SHA-256 hex digest of raw overlay YAML text."""
    return hashlib.sha256(raw_yaml.encode("utf-8")).hexdigest()


def parse_overlay_yaml(raw_yaml: str) -> OverlaySpec:
    """Safely parse and strictly validate an untrusted overlay YAML string."""
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        msg = f"Invalid overlay YAML syntax: {exc}"
        raise OverlayValidationError(msg) from exc

    if not isinstance(parsed, dict):
        msg = "Overlay YAML must be a mapping at the top level."
        raise OverlayValidationError(msg)

    for key in parsed:
        key_str = str(key)
        if "dockerfile" in key_str.lower():
            msg = f"Dockerfile patches are not allowed in overlays (rejected key {key_str!r})."
            raise OverlayValidationError(msg)

    try:
        return OverlaySpec.model_validate(parsed)
    except OverlayValidationError:
        raise
    except Exception as exc:
        msg = f"Overlay validation failed: {exc}"
        raise OverlayValidationError(msg) from exc


def redact_env_map(env_map: dict[str, str] | None) -> dict[str, str]:
    """Redact sensitive environment variable values before writing to status logs."""
    if not env_map:
        return {}
    sanitized: dict[str, str] = {}
    for key in sorted(env_map):
        if _SENSITIVE_ENV_KEY_RE.search(key):
            sanitized[key] = "[REDACTED]"
        else:
            sanitized[key] = redact_secrets(env_map[key])
    return sanitized


def resolve_input_source_id(
    *,
    arxiv_url: str,
    trace_events: list[dict[str, str | None]],
) -> str:
    """Return canonical input source provenance (URL or pdf:sha256:<digest>, never a path)."""
    for event in trace_events:
        detail = event.get("detail") or ""
        if "stored input PDF" in detail:
            match = _PDF_SHA_RE.search(detail)
            if match is not None:
                return f"pdf:sha256:{match.group(1)}"
            return "pdf:sha256:unknown"
    return arxiv_url


def append_status_event(
    log_path: Path,
    *,
    event: OverlayState,
    overlay_id: str,
    overlay_hash: str,
    actor: str,
    claim_id: str,
    from_state: OverlayState | None,
    to_state: OverlayState,
    input_source: str,
    original_verdict_ref: str,
    new_verdict_ref: str | None = None,
    recorded_pins: list[str] | None = None,
    recorded_env: dict[str, str] | None = None,
    detail: str = "",
) -> dict[str, Any]:
    """Append one immutable provenance entry to runs/<job_id>/status_log.jsonl."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry: dict[str, Any] = {
        "timestamp": utc_now_iso(),
        "event": event.value,
        "overlay_id": overlay_id,
        "overlay_hash": overlay_hash,
        "actor": actor,
        "claim_id": claim_id,
        "from_state": from_state.value if from_state is not None else None,
        "to_state": to_state.value,
        "input_source": input_source,
        "original_verdict_ref": original_verdict_ref,
        "new_verdict_ref": new_verdict_ref,
        "recorded_pins": list(recorded_pins or []),
        "recorded_env": redact_env_map(recorded_env),
        "detail": redact_secrets(detail),
    }
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=False) + "\n")
    return entry


def read_status_events(log_path: Path) -> list[dict[str, Any]]:
    """Read all events from runs/<job_id>/status_log.jsonl."""
    if not log_path.is_file():
        return []
    events: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events
