"""Stub Stage 2 runner returning golden fixture verdicts and canned run events."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mesh.contracts import Claim, RunConfig, Verdict, VerdictsFile

DEFAULT_VERDICTS_FIXTURE = Path(__file__).resolve().parents[4] / "fixtures" / "verdicts.json"


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class FakeClaimRunner:
    """Offline ClaimRunner stub backed by a local VerdictsFile JSON fixture."""

    def __init__(
        self,
        fixture_path: Path = DEFAULT_VERDICTS_FIXTURE,
        *,
        event_sink: Any = None,
    ) -> None:
        self._fixture_path = fixture_path
        self._event_sink = event_sink
        self._seq = 0
        self._seq_lock = threading.Lock()

    def _emit(self, event_type: str, claim_id: str, payload: dict[str, Any]) -> None:
        if self._event_sink is None:
            return
        with self._seq_lock:
            self._seq += 1
            seq = self._seq
        self._event_sink.emit(
            {
                "seq": seq,
                "ts": _utc_now_iso(),
                "type": event_type,
                "claim_id": claim_id,
                "payload": payload,
            }
        )

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict:
        del run_config
        self._emit("phase_started", claim.claim_id, {"phase": "A_install", "network": "allowlist"})
        self._emit("phase_started", claim.claim_id, {"phase": "B_run", "network": "none"})
        self._emit("claim_started", claim.claim_id, {"argv": list(claim.entry.argv)})
        self._emit(
            "resource_sample",
            claim.claim_id,
            {
                "cpu_pct": 12.5,
                "mem_mb": 256.0,
                "elapsed_s": 1.2,
                "timeout_s": float(claim.entry.timeout_s),
            },
        )

        verdicts_file = VerdictsFile.model_validate_json(
            self._fixture_path.read_text(encoding="utf-8")
        )
        verdict = verdicts_file.verdicts[0].model_copy(update={"claim_id": claim.claim_id})
        for candidate in verdicts_file.verdicts:
            if candidate.claim_id == claim.claim_id:
                verdict = candidate
                break

        self._emit(
            "verdict_ready",
            claim.claim_id,
            {
                "verdict": verdict.verdict.value,
                "reason_code": verdict.reason_code.value,
            },
        )
        return verdict
