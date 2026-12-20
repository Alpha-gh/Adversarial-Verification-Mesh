"""Tests for GitHub repository link extraction and official-repo ranking."""

from __future__ import annotations

from mesh.ingest import extract_github_links, find_official_repo, rank_repo_candidates


def test_extracts_and_normalizes_github_links() -> None:
    text = (
        "Code at https://github.com/acme-research/meshnet/tree/main/scripts. "
        "Also ignore https://github.com/topics/pytorch and https://gitlab.com/foo/bar. "
        "Bare mention github.com/acme-research/meshnet.git."
    )
    hits = extract_github_links(text, source="abstract")
    assert [h.slug for h in hits] == ["acme-research/meshnet", "acme-research/meshnet"]
    assert all(h.url == "https://github.com/acme-research/meshnet" for h in hits)


def test_ranks_official_repo_above_unrelated_frameworks_and_baselines() -> None:
    abstract = (
        "We introduce MeshNet for reproducible benchmarks. "
        "Our code is available at https://github.com/acme-research/meshnet."
    )
    footnotes = [
        "Our baseline is adapted from https://github.com/other-lab/old-baseline.",
        "Built with PyTorch (https://github.com/pytorch/pytorch).",
    ]
    readme = (
        "See also https://github.com/huggingface/transformers and "
        "compare with https://github.com/rival/other-net."
    )

    ranked = rank_repo_candidates(
        abstract=abstract,
        footnotes=footnotes,
        readme=readme,
        paper_title="MeshNet: Reproducible Table Benchmarks",
    )
    assert ranked[0].repo.slug == "acme-research/meshnet"
    assert ranked[0].score > ranked[1].score

    best = find_official_repo(
        abstract=abstract,
        footnotes=footnotes,
        readme=readme,
        paper_title="MeshNet: Reproducible Table Benchmarks",
    )
    assert best is not None
    assert best.repo.slug == "acme-research/meshnet"


def test_ignores_only_unrelated_generic_framework_links() -> None:
    best = find_official_repo(
        abstract="Implemented in PyTorch (https://github.com/pytorch/pytorch).",
        footnotes=["Based on https://github.com/huggingface/transformers."],
        paper_title="Novel Audio Transformer",
    )
    assert best is None


def test_returns_none_when_no_repo_link_exists() -> None:
    assert find_official_repo(abstract="No code link here.", paper_title="Theory Paper") is None
