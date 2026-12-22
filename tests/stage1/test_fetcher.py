"""Offline tests for arXiv fetcher: metadata, archive safety, caching, rate limit."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
from pathlib import Path

import pytest

from mesh.ingest import (
    ArchiveSecurityError,
    ArxivFetcher,
    FetchError,
    HttpResponse,
    extract_safe_tex_files,
)

DATA_DIR = Path(__file__).parent / "data"


def _make_tar_gz(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in entries.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_fetch_latex_caches_and_rate_limits(tmp_path: Path) -> None:
    xml_bytes = (DATA_DIR / "sample_metadata.xml").read_bytes()
    tex_bytes = (DATA_DIR / "sample_paper.tex").read_bytes()
    tar_bytes = _make_tar_gz({"main.tex": tex_bytes, "fig.png": b"ignored"})

    requested_urls: list[str] = []
    clock = FakeClock()

    def fake_get(url: str) -> HttpResponse:
        requested_urls.append(url)
        if "export.arxiv.org/api/query" in url:
            return HttpResponse(status_code=200, body=xml_bytes, content_type="application/xml")
        if "/e-print/" in url:
            return HttpResponse(status_code=200, body=tar_bytes, content_type="application/x-tar")
        raise AssertionError(f"Unexpected URL: {url}")

    fetcher = ArxivFetcher(
        tmp_path / "cache",
        min_request_interval_s=3.0,
        http_get=fake_get,
        time_fn=clock.time,
        sleep_fn=clock.sleep,
    )

    first = fetcher.fetch("https://arxiv.org/abs/2401.01234v2")
    assert first.from_cache is False
    assert first.source_kind == "latex"
    assert first.metadata.arxiv_id == "2401.01234v2"
    assert first.metadata.title == "MeshNet: Reproducible Table Benchmarks"
    assert first.metadata.authors == ("Ada Lovelace", "Alan Turing")
    assert list(first.tex_files.keys()) == ["main.tex"]
    assert len(requested_urls) == 2
    assert clock.sleeps == [pytest.approx(3.0)]
    assert first.cache_dir == tmp_path / "cache" / "2401.01234" / "v2"

    # Second fetch must hit disk cache with ZERO network requests and ZERO sleeps.
    second = fetcher.fetch("2401.01234v2")
    assert second.from_cache is True
    assert second.source_kind == "latex"
    assert second.tex_files == first.tex_files
    assert len(requested_urls) == 2
    assert clock.sleeps == [pytest.approx(3.0)]


def test_unversioned_input_caches_under_latest_and_records_resolved_version(
    tmp_path: Path,
) -> None:
    xml_bytes = (DATA_DIR / "sample_metadata.xml").read_bytes()
    tex_bytes = (DATA_DIR / "sample_paper.tex").read_bytes()
    gz_single = gzip.compress(tex_bytes)

    def fake_get(url: str) -> HttpResponse:
        if "export.arxiv.org/api/query" in url:
            return HttpResponse(status_code=200, body=xml_bytes)
        if "/e-print/" in url:
            return HttpResponse(status_code=200, body=gz_single)
        raise AssertionError(f"Unexpected URL: {url}")

    clock = FakeClock()
    fetcher = ArxivFetcher(
        tmp_path / "cache",
        http_get=fake_get,
        time_fn=clock.time,
        sleep_fn=clock.sleep,
    )

    paper = fetcher.fetch("2401.01234")
    assert paper.cache_dir == tmp_path / "cache" / "2401.01234" / "latest"
    assert paper.metadata.version == 2
    assert paper.metadata.arxiv_id == "2401.01234v2"
    manifest = json.loads((paper.cache_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 2
    assert manifest["arxiv_id"] == "2401.01234v2"


def test_fetch_falls_back_to_pdf_when_eprint_unavailable(tmp_path: Path) -> None:
    xml_bytes = (DATA_DIR / "sample_metadata.xml").read_bytes()
    pdf_bytes = (DATA_DIR / "sample_table.pdf").read_bytes()
    clock = FakeClock()
    calls: list[str] = []

    def fake_get(url: str) -> HttpResponse:
        calls.append(url)
        if "export.arxiv.org/api/query" in url:
            return HttpResponse(status_code=200, body=xml_bytes)
        if "/e-print/" in url:
            return HttpResponse(status_code=404, body=b"")
        if "/pdf/" in url:
            return HttpResponse(status_code=200, body=pdf_bytes, content_type="application/pdf")
        raise AssertionError(f"Unexpected URL: {url}")

    fetcher = ArxivFetcher(
        tmp_path / "cache",
        min_request_interval_s=3.0,
        http_get=fake_get,
        time_fn=clock.time,
        sleep_fn=clock.sleep,
    )

    paper = fetcher.fetch("2401.01234v2")
    assert paper.source_kind == "pdf"
    assert paper.pdf_path is not None and paper.pdf_path.is_file()
    assert len(calls) == 3
    assert len(clock.sleeps) == 2
    assert all(wait >= 3.0 for wait in clock.sleeps)

    cached = fetcher.fetch("2401.01234v2")
    assert cached.from_cache is True
    assert cached.source_kind == "pdf"
    assert len(calls) == 3


def test_old_style_id_cache_path_is_slash_safe(tmp_path: Path) -> None:
    xml_bytes = b"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/hep-th/9901001v1</id>
        <title>Old Style Paper</title>
        <summary>Summary</summary>
      </entry>
    </feed>"""
    pdf_bytes = (DATA_DIR / "sample_table.pdf").read_bytes()
    clock = FakeClock()

    def fake_get(url: str) -> HttpResponse:
        if "export.arxiv.org/api/query" in url:
            return HttpResponse(status_code=200, body=xml_bytes)
        return HttpResponse(status_code=200, body=pdf_bytes)

    fetcher = ArxivFetcher(
        tmp_path / "cache",
        http_get=fake_get,
        time_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    paper = fetcher.fetch("hep-th/9901001v1")
    assert paper.cache_dir == tmp_path / "cache" / "hep-th_9901001" / "v1"


def test_extract_safe_tex_rejects_path_traversal_and_symlinks() -> None:
    traversal = _make_tar_gz({"../evil.tex": b"bad"})
    with pytest.raises(ArchiveSecurityError):
        extract_safe_tex_files(traversal)

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(name="link.tex")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)
    with pytest.raises(ArchiveSecurityError):
        extract_safe_tex_files(buf.getvalue())


def test_rejects_unsafe_xml_entity_declaration(tmp_path: Path) -> None:
    unsafe_xml = b"<!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><feed/>"
    clock = FakeClock()

    def fake_get(url: str) -> HttpResponse:
        return HttpResponse(status_code=200, body=unsafe_xml)

    fetcher = ArxivFetcher(
        tmp_path / "cache",
        http_get=fake_get,
        time_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    with pytest.raises(FetchError):
        fetcher.fetch("2401.01234v2")


def test_fetch_latex_cache_preserves_mixed_newlines_byte_for_byte(tmp_path: Path) -> None:
    xml_bytes = (DATA_DIR / "sample_metadata.xml").read_bytes()
    mixed_tex_bytes = (
        b"\\documentclass{article}\r\n"
        b"\\begin{document}\n"
        b"Line with CRLF\r\n"
        b"Line with LF\n"
        b"\\end{document}\r\n"
    )
    tar_bytes = _make_tar_gz({"sub/main.tex": mixed_tex_bytes})
    clock = FakeClock()

    def fake_get(url: str) -> HttpResponse:
        if "export.arxiv.org/api/query" in url:
            return HttpResponse(status_code=200, body=xml_bytes, content_type="application/xml")
        if "/e-print/" in url:
            return HttpResponse(status_code=200, body=tar_bytes, content_type="application/x-tar")
        raise AssertionError(f"Unexpected URL: {url}")

    fetcher = ArxivFetcher(
        tmp_path / "cache",
        http_get=fake_get,
        time_fn=clock.time,
        sleep_fn=clock.sleep,
    )

    first = fetcher.fetch("https://arxiv.org/abs/2401.01234v2")
    second = fetcher.fetch("2401.01234v2")

    assert second.from_cache is True
    assert list(first.tex_files.keys()) == ["sub/main.tex"]
    assert second.tex_files == first.tex_files
    assert second.tex_files["sub/main.tex"].encode("utf-8") == mixed_tex_bytes

    cached_tex_path = first.cache_dir / "tex" / "sub" / "main.tex"
    assert cached_tex_path.read_bytes() == mixed_tex_bytes
