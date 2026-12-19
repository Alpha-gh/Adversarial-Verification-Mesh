"""Stub Stage 2 runner returning golden fixture verdicts."""

from pathlib import Path

from mesh.contracts import Claim, RunConfig, Verdict, VerdictsFile

DEFAULT_VERDICTS_FIXTURE = Path(__file__).resolve().parents[4] / "fixtures" / "verdicts.json"


class FakeClaimRunner:
    """Offline ClaimRunner stub backed by a local VerdictsFile JSON fixture."""

    def __init__(self, fixture_path: Path = DEFAULT_VERDICTS_FIXTURE) -> None:
        self._fixture_path = fixture_path

    def run(self, claim: Claim, run_config: RunConfig) -> Verdict:
        del run_config
        verdicts_file = VerdictsFile.model_validate_json(
            self._fixture_path.read_text(encoding="utf-8")
        )
        for verdict in verdicts_file.verdicts:
            if verdict.claim_id == claim.claim_id:
                return verdict
        return verdicts_file.verdicts[0].model_copy(update={"claim_id": claim.claim_id})
