"""Strict input validation guard accepting only public arxiv.org URLs and bare IDs."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from mesh.ingest.models import ParsedArxivInput

_BASE_ID_PATTERN = r"(?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})"
_VERSION_PATTERN = r"(?:v([1-9]\d*))?"
_ARXIV_ID_RE = re.compile(rf"^({_BASE_ID_PATTERN}){_VERSION_PATTERN}$")
_ABS_PATH_RE = re.compile(rf"^/abs/({_BASE_ID_PATTERN}{_VERSION_PATTERN})$")
_PDF_PATH_RE = re.compile(rf"^/pdf/({_BASE_ID_PATTERN}{_VERSION_PATTERN})(?:\.pdf)?$")


class InvalidArxivInputError(ValueError):
    """Raised when an input is not a valid arxiv.org abs/pdf URL or bare arXiv ID."""


def _build_parsed_input(arxiv_id: str) -> ParsedArxivInput:
    match = _ARXIV_ID_RE.match(arxiv_id)
    if match is None:
        msg = (
            f"Invalid arXiv identifier: {arxiv_id!r}. "
            "Expected e.g. '2401.01234', '2401.01234v2', or 'hep-th/9901001v1'."
        )
        raise InvalidArxivInputError(msg)

    base_id = match.group(1)
    version_str = match.group(2)
    version = int(version_str) if version_str is not None else None
    canonical_id = f"{base_id}v{version}" if version is not None else base_id

    return ParsedArxivInput(
        arxiv_id=canonical_id,
        base_id=base_id,
        version=version,
        abs_url=f"https://arxiv.org/abs/{canonical_id}",
        pdf_url=f"https://arxiv.org/pdf/{canonical_id}",
        eprint_url=f"https://arxiv.org/e-print/{canonical_id}",
    )


def _parse_url(raw_url: str) -> ParsedArxivInput:
    parsed = urlsplit(raw_url)
    if parsed.scheme not in {"http", "https"}:
        msg = f"Only public http/https arxiv.org URLs are allowed, got: {raw_url!r}"
        raise InvalidArxivInputError(msg)

    if parsed.username is not None or parsed.password is not None:
        msg = f"URLs with embedded credentials are not allowed: {raw_url!r}"
        raise InvalidArxivInputError(msg)

    if parsed.port is not None:
        msg = f"Custom ports are not allowed in arXiv URLs: {raw_url!r}"
        raise InvalidArxivInputError(msg)

    if parsed.hostname != "arxiv.org":
        msg = (
            f"Only arxiv.org URLs are allowed, got host {parsed.hostname!r}: {raw_url!r}"
        )
        raise InvalidArxivInputError(msg)

    if parsed.query or parsed.fragment:
        msg = f"Query strings and fragments are not allowed in arXiv URLs: {raw_url!r}"
        raise InvalidArxivInputError(msg)

    if ".." in parsed.path or "\\" in parsed.path:
        msg = f"Invalid path characters in arXiv URL: {raw_url!r}"
        raise InvalidArxivInputError(msg)

    abs_match = _ABS_PATH_RE.match(parsed.path)
    if abs_match is not None:
        return _build_parsed_input(abs_match.group(1))

    pdf_match = _PDF_PATH_RE.match(parsed.path)
    if pdf_match is not None:
        return _build_parsed_input(pdf_match.group(1))

    msg = (
        f"URL path must be /abs/<id> or /pdf/<id>[.pdf] on arxiv.org, got: {raw_url!r}"
    )
    raise InvalidArxivInputError(msg)


def parse_arxiv_input(raw_input: str) -> ParsedArxivInput:
    """Validate an arxiv.org abs/pdf URL or bare arXiv ID and return normalized metadata.

    Accepts:
    - ``https://arxiv.org/abs/<id>`` or ``http://arxiv.org/abs/<id>``
    - ``https://arxiv.org/pdf/<id>[.pdf]`` or ``http://arxiv.org/pdf/<id>[.pdf]``
    - Bare arXiv IDs with or without version (e.g. ``2401.01234``, ``2401.01234v2``,
      ``hep-th/9901001``), optionally prefixed with ``arXiv:``.
    """
    if not isinstance(raw_input, str):
        msg = f"arXiv input must be a string, got {type(raw_input).__name__}."
        raise InvalidArxivInputError(msg)

    cleaned = raw_input.strip()
    if not cleaned:
        msg = "arXiv input must not be empty."
        raise InvalidArxivInputError(msg)

    if "\n" in cleaned or "\r" in cleaned or "\x00" in cleaned:
        msg = f"arXiv input must not contain control characters: {raw_input!r}"
        raise InvalidArxivInputError(msg)

    if "://" in cleaned:
        return _parse_url(cleaned)

    if cleaned.lower().startswith("arxiv:"):
        cleaned = cleaned[6:].strip()

    if not _ARXIV_ID_RE.match(cleaned):
        msg = (
            f"Unsupported arXiv input: {raw_input!r}. "
            "Provide an arxiv.org /abs/ or /pdf/ URL or a bare arXiv ID "
            "(e.g. '2401.01234v2')."
        )
        raise InvalidArxivInputError(msg)

    return _build_parsed_input(cleaned)


def validate_arxiv_input(raw_input: str) -> str:
    """Validate an arXiv URL or bare ID and return the canonical version-preserving ID."""
    return parse_arxiv_input(raw_input).arxiv_id
