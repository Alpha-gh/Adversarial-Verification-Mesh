"""Privacy guard allowing only public github.com repository URLs."""

from __future__ import annotations

import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from mesh.ingest.models import ParsedGitHubRepo

_GITHUB_PATH_RE = re.compile(
    r"^/([A-Za-z0-9](?:[A-Za-z0-9\-]{0,37}[A-Za-z0-9])?)/([A-Za-z0-9_.\-]{1,100})/?$"
)
_REPO_NAME_ALLOWED_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")
_RESERVED_TOP_LEVEL_PATHS = frozenset(
    {
        "about",
        "apps",
        "collections",
        "contact",
        "customer-stories",
        "enterprise",
        "events",
        "explore",
        "features",
        "issues",
        "login",
        "logout",
        "marketplace",
        "new",
        "notifications",
        "orgs",
        "pricing",
        "pulls",
        "search",
        "security",
        "settings",
        "signup",
        "site",
        "sponsors",
        "team",
        "topics",
        "trending",
    }
)


class InvalidGitHubRepoError(ValueError):
    """Raised when a URL is not a valid public github.com/<owner>/<repo> URL."""


class PrivateRepoError(InvalidGitHubRepoError):
    """Raised when a GitHub repository is private or internal (non-public)."""


def parse_github_repo_url(raw_url: str) -> ParsedGitHubRepo:
    """Validate and normalize a public ``github.com/<owner>/<repo>`` URL.

    Rejects non-``github.com`` hosts, non-``http``/``https`` schemes, embedded
    credentials, custom ports, query strings, fragments, path traversal, and
    reserved non-repository GitHub routes.
    """
    if not isinstance(raw_url, str):
        msg = f"GitHub repository URL must be a string, got {type(raw_url).__name__}."
        raise InvalidGitHubRepoError(msg)

    url = raw_url.strip()
    if not url:
        msg = "GitHub repository URL must not be empty."
        raise InvalidGitHubRepoError(msg)

    if "\n" in url or "\r" in url or "\x00" in url:
        msg = f"GitHub repository URL must not contain control characters: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        msg = f"Only public http/https github.com repository URLs are allowed, got: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    if parsed.username is not None or parsed.password is not None:
        msg = f"GitHub URLs with embedded credentials are not allowed: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    if parsed.port is not None:
        msg = f"Custom ports are not allowed in GitHub URLs: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    if parsed.hostname != "github.com":
        msg = (
            f"Only public github.com repository URLs are allowed, "
            f"got host {parsed.hostname!r}: {raw_url!r}"
        )
        raise InvalidGitHubRepoError(msg)

    if parsed.query or parsed.fragment:
        msg = f"Query strings and fragments are not allowed in GitHub URLs: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    if ".." in parsed.path or "\\" in parsed.path:
        msg = f"Invalid path characters in GitHub URL: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    match = _GITHUB_PATH_RE.match(parsed.path)
    if match is None:
        msg = f"GitHub URL must be github.com/<owner>/<repo>, got: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    owner = match.group(1)
    repo = match.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]

    if owner.lower() in _RESERVED_TOP_LEVEL_PATHS:
        msg = f"GitHub URL does not refer to a repository: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    if not repo or repo in {".", ".."} or not _REPO_NAME_ALLOWED_RE.match(repo):
        msg = f"Invalid GitHub repository name in URL: {raw_url!r}"
        raise InvalidGitHubRepoError(msg)

    slug = f"{owner}/{repo}"
    return ParsedGitHubRepo(
        owner=owner,
        repo=repo,
        slug=slug,
        canonical_url=f"https://github.com/{slug}",
    )


def validate_github_repo_url(raw_url: str) -> str:
    """Validate a public GitHub repository URL and return its canonical HTTPS form."""
    return parse_github_repo_url(raw_url).canonical_url


def ensure_public_repo(repo_payload: Mapping[str, object]) -> None:
    """Raise :class:`PrivateRepoError` if GitHub API metadata marks a repo non-public."""
    is_private = repo_payload.get("private")
    if is_private is True:
        msg = "Repository is private; only public github.com repositories are accepted."
        raise PrivateRepoError(msg)

    visibility = repo_payload.get("visibility")
    if isinstance(visibility, str) and visibility.strip().lower() in {"private", "internal"}:
        msg = (
            f"Repository visibility is {visibility!r}; "
            "only public github.com repositories are accepted."
        )
        raise PrivateRepoError(msg)
