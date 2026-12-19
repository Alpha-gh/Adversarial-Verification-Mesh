"""Stub Stage 1 extractor returning golden fixture data."""

from pathlib import Path

from mesh.contracts import ClaimsFile

DEFAULT_CLAIMS_FIXTURE = Path(__file__).resolve().parents[4] / "fixtures" / "claims.json"
DEFAULT_PDF_CLAIMS_FIXTURE = (
    Path(__file__).resolve().parents[4] / "fixtures" / "claims_pdf_upload.json"
)


class FakeClaimExtractor:
    """Offline ClaimExtractor and PdfClaimExtractor stub backed by local fixtures."""

    def __init__(
        self,
        fixture_path: Path = DEFAULT_CLAIMS_FIXTURE,
        pdf_fixture_path: Path = DEFAULT_PDF_CLAIMS_FIXTURE,
    ) -> None:
        self._fixture_path = fixture_path
        self._pdf_fixture_path = pdf_fixture_path

    def extract(self, arxiv_url: str) -> ClaimsFile:
        del arxiv_url
        raw = self._fixture_path.read_text(encoding="utf-8")
        return ClaimsFile.model_validate_json(raw)

    def extract_pdf(
        self,
        pdf_path: Path,
        *,
        repo_url: str | None = None,
        source_sha256: str | None = None,
    ) -> ClaimsFile:
        del pdf_path
        claims_file = ClaimsFile.model_validate_json(
            self._pdf_fixture_path.read_text(encoding="utf-8")
        )
        updates: dict[str, object] = {}

        if source_sha256 is not None:
            short_sha = source_sha256[:12]
            paper = claims_file.paper.model_copy(update={"source_sha256": source_sha256})
            updated_claims = [
                claim.model_copy(
                    update={
                        "claim_id": f"pdf:{short_sha}#{claim.claim_id.split('#', 1)[1]}"
                        if "#" in claim.claim_id
                        else f"pdf:{short_sha}"
                    }
                )
                for claim in claims_file.claims
            ]
            updates["paper"] = paper
            updates["claims"] = updated_claims

        if repo_url is not None and claims_file.repo is not None:
            updates["repo"] = claims_file.repo.model_copy(update={"url": repo_url})

        return claims_file.model_copy(update=updates) if updates else claims_file
