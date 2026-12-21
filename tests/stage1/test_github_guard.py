"""Tests for the public-only GitHub repository privacy guard."""

from __future__ import annotations

import pytest

from mesh.ingest import (
    InvalidGitHubRepoError,
    PrivateRepoError,
    ensure_public_repo,
    parse_github_repo_url,
    validate_github_repo_url,
)


@pytest.mark.parametrize(
    ("raw_url", "expected_slug", "expected_url"),
    [
        (
            "https://github.com/acme-research/meshnet",
            "acme-research/meshnet",
            "https://github.com/acme-research/meshnet",
        ),
        (
            "http://github.com/acme-research/meshnet/",
            "acme-research/meshnet",
            "https://github.com/acme-research/meshnet",
        ),
        (
            "https://github.com/acme-research/meshnet.git",
            "acme-research/meshnet",
            "https://github.com/acme-research/meshnet",
        ),
        (
            "https://github.com/org123/my_repo.v2",
            "org123/my_repo.v2",
            "https://github.com/org123/my_repo.v2",
        ),
    ],
)
def test_valid_public_github_urls(
    raw_url: str,
    expected_slug: str,
    expected_url: str,
) -> None:
    parsed = parse_github_repo_url(raw_url)
    assert parsed.slug == expected_slug
    assert parsed.canonical_url == expected_url
    assert validate_github_repo_url(raw_url) == expected_url


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "https://gitlab.com/acme/meshnet",
        "https://bitbucket.org/acme/meshnet",
        "https://huggingface.co/acme/meshnet",
        "https://github.com.evil.com/acme/meshnet",
        "https://api.github.com/repos/acme/meshnet",
        "https://raw.githubusercontent.com/acme/meshnet/main/README.md",
        "git@github.com:acme/meshnet.git",
        "ssh://git@github.com/acme/meshnet.git",
        "git://github.com/acme/meshnet.git",
        "file:///tmp/repo",
        "https://user:secret@github.com/acme/meshnet",
        "https://github.com:8443/acme/meshnet",
        "https://github.com/acme/meshnet?tab=readme",
        "https://github.com/acme/meshnet#section",
        "https://github.com/acme/../other/repo",
        "https://github.com/acme",
        "https://github.com/topics/machine-learning",
        "https://github.com/orgs/acme",
        "https://github.com/settings/tokens",
        "https://github.com/acme/.git",
        "https://github.com/acme/meshnet\nhttps://evil.com",
    ],
)
def test_rejects_non_github_and_malformed_urls(bad_url: str) -> None:
    with pytest.raises(InvalidGitHubRepoError):
        parse_github_repo_url(bad_url)


def test_ensure_public_repo_rejects_private_and_internal() -> None:
    ensure_public_repo({"private": False, "visibility": "public"})

    with pytest.raises(PrivateRepoError):
        ensure_public_repo({"private": True, "visibility": "private"})

    with pytest.raises(PrivateRepoError):
        ensure_public_repo({"private": False, "visibility": "internal"})
