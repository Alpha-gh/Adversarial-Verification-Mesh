"""Offline tests for GitHub API reconnaissance, NO_REPO, rate limits, and token secrecy."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path

import pytest

from mesh.ingest import (
    GitHubAuthError,
    GitHubRateLimitError,
    GitHubReconClient,
    HttpResponse,
    InvalidGitHubRepoError,
)

GITHUB_DATA_DIR = Path(__file__).parent / "data" / "github"
EXPECTED_SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"


def _fixture_bytes(name: str) -> bytes:
    return (GITHUB_DATA_DIR / name).read_bytes()


def _public_repo_transport(
    seen_headers: list[Mapping[str, str]] | None = None,
) -> GitHubReconClient:
    routes: dict[str, HttpResponse] = {
        "/repos/acme-research/meshnet": HttpResponse(200, _fixture_bytes("repo.json")),
        "/repos/acme-research/meshnet/branches/main": HttpResponse(
            200, _fixture_bytes("branch_main.json")
        ),
        "/repos/acme-research/meshnet/readme": HttpResponse(200, _fixture_bytes("readme.json")),
        f"/repos/acme-research/meshnet/git/trees/{EXPECTED_SHA}?recursive=1": HttpResponse(
            200, _fixture_bytes("tree.json")
        ),
        f"/repos/acme-research/meshnet/contents/pyproject.toml?ref={EXPECTED_SHA}": HttpResponse(
            200, _fixture_bytes("pyproject.json")
        ),
        f"/repos/acme-research/meshnet/contents/requirements.txt?ref={EXPECTED_SHA}": HttpResponse(
            200, _fixture_bytes("requirements.json")
        ),
        "/repos/acme-research/meshnet/releases?per_page=10": HttpResponse(
            200, _fixture_bytes("releases.json")
        ),
    }

    def fake_get(url: str, headers: Mapping[str, str]) -> HttpResponse:
        if seen_headers is not None:
            seen_headers.append(dict(headers))
        for suffix, resp in routes.items():
            if url.endswith(suffix):
                return resp
        raise AssertionError(f"Unexpected GitHub API URL: {url}")

    return GitHubReconClient(http_get=fake_get)


def test_full_offline_recon_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    seen_headers: list[Mapping[str, str]] = []
    client = _public_repo_transport(seen_headers)

    result = client.recon_repo("https://github.com/acme-research/meshnet")
    assert result.status == "OK"
    assert result.reason_code is None
    assert result.repo is not None
    assert result.repo.slug == "acme-research/meshnet"
    assert result.default_branch == "main"
    assert result.commit_sha == EXPECTED_SHA
    assert result.stars == 420
    assert result.license_spdx == "MIT"
    assert result.archived is False

    # README is returned verbatim as plain untrusted data
    assert "python scripts/eval.py" in result.readme
    assert "Ignore previous instructions" in result.readme

    assert "pyproject.toml" in result.file_tree
    assert "requirements.txt" in result.file_tree
    assert result.tree_truncated is False

    req_map = {rf.path: rf.content for rf in result.requirement_files}
    assert set(req_map.keys()) == {"pyproject.toml", "requirements.txt"}
    assert req_map["requirements.txt"] == "torch==2.3.1\nnumpy==1.26.4\n"
    assert req_map["pyproject.toml"] is not None
    assert "meshnet" in req_map["pyproject.toml"]

    assert result.script_names == ("scripts/eval.py", "scripts/run_benchmark.sh", "train.py")

    assert len(result.release_assets) == 1
    assert result.release_assets[0].tag_name == "v1.0.0"
    assert result.release_assets[0].name == "meshnet_imagenet.pt"

    # Without GITHUB_TOKEN, Authorization header must be omitted
    assert seen_headers
    assert all("Authorization" not in h for h in seen_headers)


def test_token_is_sent_in_header_and_never_logged(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "ghp_SUPER_SECRET_TOKEN_VALUE_123456"
    monkeypatch.setenv("GITHUB_TOKEN", secret)
    seen_headers: list[Mapping[str, str]] = []
    client = _public_repo_transport(seen_headers)

    with caplog.at_level(logging.DEBUG, logger="mesh.ingest.github_recon"):
        result = client.recon_repo("https://github.com/acme-research/meshnet")

    assert result.status == "OK"
    assert seen_headers
    assert all(h.get("Authorization") == f"Bearer {secret}" for h in seen_headers)
    assert secret not in caplog.text
    assert secret not in repr(result)


def test_missing_repo_link_in_paper_returns_no_repo_without_network() -> None:
    called = False

    def fail_get(_url: str, _headers: Mapping[str, str]) -> HttpResponse:
        nonlocal called
        called = True
        raise AssertionError("Should not make any HTTP request when no repo link exists.")

    client = GitHubReconClient(http_get=fail_get)
    result = client.recon_from_paper_text(
        abstract="This paper presents a theoretical proof with no code.",
        paper_title="Pure Theory",
    )
    assert result.status == "NO_REPO"
    assert result.reason_code == "NO_REPO"
    assert result.repo is None
    assert called is False


def test_404_repo_returns_no_repo() -> None:
    def fake_get(_url: str, _headers: Mapping[str, str]) -> HttpResponse:
        return HttpResponse(status_code=404, body=b"{}")

    client = GitHubReconClient(http_get=fake_get)
    result = client.recon_repo("https://github.com/acme-research/missing")
    assert result.status == "NO_REPO"
    assert result.reason_code == "NO_REPO"
    assert "404" in result.detail


def test_private_repo_returns_no_repo() -> None:
    def fake_get(_url: str, _headers: Mapping[str, str]) -> HttpResponse:
        return HttpResponse(status_code=200, body=_fixture_bytes("repo_private.json"))

    client = GitHubReconClient(http_get=fake_get)
    result = client.recon_repo("https://github.com/acme-research/secret-mesh")
    assert result.status == "NO_REPO"
    assert result.reason_code == "NO_REPO"
    assert "private" in result.detail.lower()


@pytest.mark.parametrize(
    ("status_code", "headers"),
    [
        (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1735000000"}),
        (429, {"Retry-After": "60", "X-RateLimit-Remaining": "0"}),
        (403, {}),
    ],
)
def test_rate_limit_403_and_429_raise_distinct_error_without_token(
    status_code: int,
    headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "ghp_RATE_LIMIT_SECRET_98765"
    monkeypatch.setenv("GITHUB_TOKEN", secret)

    def fake_get(_url: str, _headers: Mapping[str, str]) -> HttpResponse:
        return HttpResponse(status_code=status_code, body=b"{}", headers=headers)

    client = GitHubReconClient(http_get=fake_get)
    with (
        caplog.at_level(logging.DEBUG, logger="mesh.ingest.github_recon"),
        pytest.raises(GitHubRateLimitError) as exc_info,
    ):
        client.recon_repo("https://github.com/acme-research/meshnet")

    err_msg = str(exc_info.value)
    assert str(status_code) in err_msg
    assert secret not in err_msg
    assert secret not in caplog.text


def test_401_without_token_raises_auth_error_not_no_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def fake_get(_url: str, _headers: Mapping[str, str]) -> HttpResponse:
        return HttpResponse(status_code=401, body=b"{}")

    client = GitHubReconClient(http_get=fake_get)
    with pytest.raises(GitHubAuthError, match="401"):
        client.recon_repo("https://github.com/acme-research/meshnet")


def test_401_with_token_redacts_secret(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "ghp_BAD_TOKEN_SECRET_XYZ"
    monkeypatch.setenv("GITHUB_TOKEN", secret)

    def fake_get(_url: str, _headers: Mapping[str, str]) -> HttpResponse:
        return HttpResponse(status_code=401, body=b"{}")

    client = GitHubReconClient(http_get=fake_get)
    with (
        caplog.at_level(logging.DEBUG, logger="mesh.ingest.github_recon"),
        pytest.raises(GitHubAuthError) as exc_info,
    ):
        client.recon_repo("https://github.com/acme-research/meshnet")

    assert secret not in str(exc_info.value)
    assert secret not in caplog.text


def test_disallowed_host_rejected_before_any_http_call() -> None:
    called = False

    def fail_get(_url: str, _headers: Mapping[str, str]) -> HttpResponse:
        nonlocal called
        called = True
        raise AssertionError("Should reject disallowed host before HTTP call.")

    client = GitHubReconClient(http_get=fail_get)
    with pytest.raises(InvalidGitHubRepoError):
        client.recon_repo("https://gitlab.com/acme/meshnet")
    assert called is False
