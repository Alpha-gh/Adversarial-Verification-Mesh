"""Additive typed payload models for Stage 2 runner progress events."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mesh.contracts.enums import VERDICT_REASON_CODES, ReasonCode, VerdictKind


class _EventPayloadModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventPhase(StrEnum):
    """Sandbox execution phases reported by phase_started events."""

    A_INSTALL = "A_install"
    B_RUN = "B_run"


class EventNetwork(StrEnum):
    """Network policy active during a sandbox phase."""

    ALLOWLIST = "allowlist"
    NONE = "none"


class PhaseStartedPayload(_EventPayloadModel):
    """Payload for phase_started events."""

    phase: EventPhase
    network: EventNetwork


class ClaimStartedPayload(_EventPayloadModel):
    """Payload for claim_started events."""

    argv: list[str]


class ResourceSamplePayload(_EventPayloadModel):
    """Payload for resource_sample events."""

    cpu_pct: float = Field(ge=0.0)
    mem_mb: float = Field(ge=0.0)
    elapsed_s: float = Field(ge=0.0)
    timeout_s: float = Field(gt=0.0)


class LogLinePayload(_EventPayloadModel):
    """Payload for log_line events emitted during sandbox execution."""

    stream: Literal["stdout", "stderr"]
    line: str


class VerdictReadyPayload(_EventPayloadModel):
    """Payload for verdict_ready events."""

    verdict: VerdictKind
    reason_code: ReasonCode

    @model_validator(mode="after")
    def _check_reason_code_matches_verdict(self) -> Self:
        allowed = VERDICT_REASON_CODES[self.verdict]
        if self.reason_code not in allowed:
            msg = (
                f"reason_code {self.reason_code!r} is invalid for verdict "
                f"{self.verdict!r}; allowed: {sorted(allowed)}"
            )
            raise ValueError(msg)
        return self


EVENT_PAYLOAD_MODELS: dict[str, type[BaseModel]] = {
    "phase_started": PhaseStartedPayload,
    "claim_started": ClaimStartedPayload,
    "resource_sample": ResourceSamplePayload,
    "log_line": LogLinePayload,
    "verdict_ready": VerdictReadyPayload,
}
