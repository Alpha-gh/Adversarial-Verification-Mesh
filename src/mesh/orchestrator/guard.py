"""Public arXiv URL validation guard."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

_ARXIV_ID_CORE = r"(?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
_ARXIV_ID_RE = re.compile(rf"^{_ARXIV_ID_CORE}$")
_ABS_PATH_RE = re.compile(rf"^/abs/({_ARXIV_ID_CORE})$")
_PDF_PATH_RE = re.compile(rf"^/pdf/({_ARXIV_ID_CORE})(?:\.pdf)?$")
_GITHUB_REPO_PATH_RE = re.compile(r"^/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)/?$")


class InvalidInputURLError(ValueError):
    """Raised when an input URL is not a public arxiv.org abs or pdf URL."""


def _parse_and_match(raw_url: str) -> tuple[str, str]:
    url = raw_url.strip()
    if not url:
        msg = "Input URL must not be empty."
        raise InvalidInputURLError(msg)

    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        msg = f"Only public http/https arxiv.org URLs are allowed, got: {raw_url!r}"
        raise InvalidInputURLError(msg)

    if parsed.username is not None or parsed.password is not None:
        msg = f"URLs with embedded credentials are not allowed: {raw_url!r}"
        raise InvalidInputURLError(msg)

    if parsed.port is not None:
        msg = f"Custom ports are not allowed in arXiv URLs: {raw_url!r}"
        raise InvalidInputURLError(msg)

    if parsed.hostname != "arxiv.org":
        msg = f"Only public arxiv.org URLs are allowed, got host {parsed.hostname!r}: {raw_url!r}"
        raise InvalidInputURLError(msg)

    if parsed.query or parsed.fragment:
        msg = f"Query strings and fragments are not allowed in arXiv URLs: {raw_url!r}"
        raise InvalidInputURLError(msg)

    if ".." in parsed.path:
        msg = f"Path traversal is not allowed in arXiv URLs: {raw_url!r}"
        raise InvalidInputURLError(msg)

    abs_match = _ABS_PATH_RE.match(parsed.path)
    if abs_match:
        arxiv_id = abs_match.group(1)
        return f"https://arxiv.org/abs/{arxiv_id}", arxiv_id

    pdf_match = _PDF_PATH_RE.match(parsed.path)
    if pdf_match:
        arxiv_id = pdf_match.group(1)
        return f"https://arxiv.org/pdf/{arxiv_id}", arxiv_id

    msg = f"URL path must be /abs/<id> or /pdf/<id>[.pdf] on arxiv.org, got: {raw_url!r}"
    raise InvalidInputURLError(msg)


def validate_arxiv_url(url: str) -> str:
    """Validate and normalize a public arxiv.org abs or pdf URL."""
    canonical_url, _ = _parse_and_match(url)
    return canonical_url


def extract_arxiv_id(url: str) -> str:
    """Validate a public arxiv.org URL and return the paper's arXiv identifier."""
    _, arxiv_id = _parse_and_match(url)
    return arxiv_id


def validate_arxiv_id(raw_id: str) -> str:
    """Validate a bare arXiv identifier (modern or old-style, optional version)."""
    cleaned = raw_id.strip()
    if cleaned.lower().startswith("arxiv:"):
        cleaned = cleaned[6:].strip()
    if not _ARXIV_ID_RE.match(cleaned):
        msg = (
            f"Invalid arXiv identifier format: {raw_id!r}. "
            "Expected e.g. '2401.01234v2' or 'hep-th/9901001'."
        )
        raise InvalidInputURLError(msg)
    return cleaned


def arxiv_id_to_abs_url(arxiv_id: str) -> str:
    """Convert a validated arXiv identifier to its canonical https://arxiv.org/abs/<id> URL."""
    validated = validate_arxiv_id(arxiv_id)
    return f"https://arxiv.org/abs/{validated}"


def validate_github_repo_url(raw_url: str) -> str:
    """Validate and normalize a public github.com/<owner>/<repo> URL."""
    url = raw_url.strip()
    if not url:
        msg = "Repository URL must not be empty."
        raise InvalidInputURLError(msg)

    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        msg = f"Only public http/https github.com repository URLs are allowed, got: {raw_url!r}"
        raise InvalidInputURLError(msg)
    if parsed.username is not None or parsed.password is not None:
        msg = f"Repository URLs with embedded credentials are not allowed: {raw_url!r}"
        raise InvalidInputURLError(msg)
    if parsed.port is not None:
        msg = f"Custom ports are not allowed in repository URLs: {raw_url!r}"
        raise InvalidInputURLError(msg)
    if parsed.hostname != "github.com":
        msg = (
            f"Only public github.com repository URLs are allowed, got host "
            f"{parsed.hostname!r}: {raw_url!r}"
        )
        raise InvalidInputURLError(msg)
    if parsed.query or parsed.fragment or ".." in parsed.path:
        msg = f"Invalid repository URL path/query/fragment: {raw_url!r}"
        raise InvalidInputURLError(msg)

    match = _GITHUB_REPO_PATH_RE.match(parsed.path)
    if match is None:
        msg = f"Repository URL must be github.com/<owner>/<repo>, got: {raw_url!r}"
        raise InvalidInputURLError(msg)

    owner, repo = match.group(1), match.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not owner or not repo:
        msg = f"Repository URL must include owner and repository name, got: {raw_url!r}"
        raise InvalidInputURLError(msg)
    return f"https://github.com/{owner}/{repo}"
