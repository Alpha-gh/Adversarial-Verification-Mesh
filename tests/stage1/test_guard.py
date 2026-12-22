"""Tests for the arXiv URL and bare identifier input guard."""

from __future__ import annotations

import pytest

from mesh.ingest import InvalidArxivInputError, parse_arxiv_input, validate_arxiv_input


@pytest.mark.parametrize(
    ("raw_input", "expected_id", "expected_base", "expected_version"),
    [
        ("2401.01234", "2401.01234", "2401.01234", None),
        ("2401.01234v2", "2401.01234v2", "2401.01234", 2),
        ("2401.12345v1", "2401.12345v1", "2401.12345", 1),
        ("arXiv:2401.01234v3", "2401.01234v3", "2401.01234", 3),
        ("hep-th/9901001", "hep-th/9901001", "hep-th/9901001", None),
        ("hep-th/9901001v4", "hep-th/9901001v4", "hep-th/9901001", 4),
        ("https://arxiv.org/abs/2401.01234", "2401.01234", "2401.01234", None),
        ("http://arxiv.org/abs/2401.01234v2", "2401.01234v2", "2401.01234", 2),
        ("https://arxiv.org/pdf/2401.01234", "2401.01234", "2401.01234", None),
        ("https://arxiv.org/pdf/2401.01234v2.pdf", "2401.01234v2", "2401.01234", 2),
        ("https://arxiv.org/pdf/hep-th/9901001.pdf", "hep-th/9901001", "hep-th/9901001", None),
    ],
)
def test_valid_arxiv_inputs(
    raw_input: str,
    expected_id: str,
    expected_base: str,
    expected_version: int | None,
) -> None:
    parsed = parse_arxiv_input(raw_input)
    assert parsed.arxiv_id == expected_id
    assert parsed.base_id == expected_base
    assert parsed.version == expected_version
    assert parsed.abs_url == f"https://arxiv.org/abs/{expected_id}"
    assert parsed.pdf_url == f"https://arxiv.org/pdf/{expected_id}"
    assert parsed.eprint_url == f"https://arxiv.org/e-print/{expected_id}"
    assert validate_arxiv_input(raw_input) == expected_id


@pytest.mark.parametrize(
    "bad_input",
    [
        "",
        "   ",
        "https://evil.com/abs/2401.01234",
        "https://arxiv.org.evil.com/abs/2401.01234",
        "https://export.arxiv.org/abs/2401.01234",
        "https://github.com/owner/repo",
        "ftp://arxiv.org/abs/2401.01234",
        "file:///etc/passwd",
        "https://user:pass@arxiv.org/abs/2401.01234",
        "https://arxiv.org:8443/abs/2401.01234",
        "https://arxiv.org/abs/2401.01234?foo=bar",
        "https://arxiv.org/abs/2401.01234#frag",
        "https://arxiv.org/abs/../pdf/2401.01234",
        "https://arxiv.org/e-print/2401.01234",
        "https://arxiv.org/html/2401.01234",
        "https://arxiv.org/list/cs.LG/recent",
        "2401.01234v0",
        "2401.012",
        "2401.012345v1",
        "not-an-arxiv-id",
        "2401.01234\nhttps://evil.com",
    ],
)
def test_rejects_non_arxiv_and_malformed_inputs(bad_input: str) -> None:
    with pytest.raises(InvalidArxivInputError):
        parse_arxiv_input(bad_input)
