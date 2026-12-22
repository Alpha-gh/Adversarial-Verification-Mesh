"""CLI entry point: ``python -m mesh.extractor <arxiv_url>`` writes claims.json & dropped.json."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from mesh.extractor.extractor import ArxivClaimExtractor, ExtractorSettings
from mesh.ingest.fetcher import ArxivFetcher
from mesh.ingest.github_recon import GitHubReconClient
from mesh.llm.gemini import GeminiLLMClient
from mesh.llm.models import DEFAULT_MAX_TOKENS, LLMMode, LLMSettings


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mesh.extractor",
        description="Extract validated ClaimsFile JSON from a public arXiv paper.",
    )
    parser.add_argument("arxiv_url", help="Public arxiv.org abs/pdf URL or bare arXiv ID.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("claims.json"),
        help="Path to write validated claims.json (default: claims.json).",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(".mesh_cache"),
        help="Disk cache directory for arXiv fetches and LLM responses.",
    )
    parser.add_argument(
        "--cassette",
        type=Path,
        default=None,
        help="Path to LLM cassette JSON file (for record/replay offline mode).",
    )
    parser.add_argument(
        "--mode",
        choices=("live", "record", "replay"),
        default="live",
        help="LLM client mode (default: live).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="LLM model name (overrides GEMINI_MODEL env var).",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=f"Per-job LLM token cap (default: {DEFAULT_MAX_TOKENS}).",
    )
    parser.add_argument(
        "--max-claims",
        type=int,
        default=3,
        help="Maximum number of top-ranked claims to keep (default: 3).",
    )
    parser.add_argument(
        "--allow-gpu",
        action="store_true",
        help="Keep GPU-requiring claims instead of skipping them with GPU_REQUIRED.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    extractor: ArxivClaimExtractor | None = None,
) -> int:
    """Run Stage 1 extraction and write ``claims.json`` and sibling ``dropped.json``."""
    args = _build_parser().parse_args(argv)
    mode: LLMMode = args.mode

    if extractor is None:
        llm_settings = LLMSettings(
            model=args.model,
            cache_dir=args.cache_dir / "llm",
            cassette_path=args.cassette,
            mode=mode,
            max_tokens=args.max_tokens,
        )
        llm_client = GeminiLLMClient(llm_settings)
        fetcher = ArxivFetcher(args.cache_dir / "arxiv")
        recon_client = GitHubReconClient()
        settings = ExtractorSettings(
            max_claims=args.max_claims,
            skip_gpu_claims=not args.allow_gpu,
        )
        active_extractor = ArxivClaimExtractor(
            fetcher=fetcher,
            recon_client=recon_client,
            llm_client=llm_client,
            settings=settings,
        )
    else:
        active_extractor = extractor

    claims_file = active_extractor.extract(args.arxiv_url)

    output_path: Path = args.output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes((claims_file.model_dump_json(indent=2) + "\n").encode("utf-8"))

    dropped_path = output_path.parent / "dropped.json"
    dropped_payload = [item.to_dict() for item in active_extractor.last_dropped]
    dropped_path.write_bytes((json.dumps(dropped_payload, indent=2) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
