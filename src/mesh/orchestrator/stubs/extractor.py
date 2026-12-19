"""Stub Stage 1 extractor returning golden fixture data."""

from pathlib import Path

from mesh.contracts import ClaimsFile

DEFAULT_CLAIMS_FIXTURE = Path(__file__).resolve().parents[4] / "fixtures" / "claims.json"


class FakeClaimExtractor:
    """Offline ClaimExtractor stub backed by a local ClaimsFile JSON fixture."""

    def __init__(self, fixture_path: Path = DEFAULT_CLAIMS_FIXTURE) -> None:
        self._fixture_path = fixture_path

    def extract(self, arxiv_url: str) -> ClaimsFile:
        del arxiv_url
        raw = self._fixture_path.read_text(encoding="utf-8")
        return ClaimsFile.model_validate_json(raw)
