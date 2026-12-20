"""arXiv metadata, LaTeX source archive, and PDF fallback fetcher with disk caching."""

from __future__ import annotations

import gzip
import io
import json
import re
import tarfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from mesh.ingest.guard import parse_arxiv_input
from mesh.ingest.models import FetchedPaper, PaperMetadata, ParsedArxivInput, SourceKind

ARXIV_API_BASE_URL = "https://export.arxiv.org/api/query"
DEFAULT_MIN_REQUEST_INTERVAL_S = 3.0
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_USER_AGENT = "mesh-reproducibility-bot/0.1 (academic reproducibility research)"
MAX_ARCHIVE_FILES = 200
MAX_SINGLE_TEX_BYTES = 5 * 1024 * 1024
MAX_TOTAL_EXTRACTED_BYTES = 25 * 1024 * 1024
MAX_PDF_BYTES = 50 * 1024 * 1024

_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
_VERSIONED_ID_RE = re.compile(r"/abs/(.+?)(?:v([1-9]\d*))?$")
_XML_UNSAFE_DECL_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_PDF_MAGIC = b"%PDF"
_GZIP_MAGIC = b"\x1f\x8b"


class FetchError(RuntimeError):
    """Raised when fetching arXiv metadata, source archive, or PDF fails."""


class ArchiveSecurityError(ValueError):
    """Raised when a downloaded source archive violates safety constraints."""


@dataclass(frozen=True)
class HttpResponse:
    """Minimal HTTP response wrapper for pluggable offline/online transports."""

    status_code: int
    body: bytes
    content_type: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)


HttpGetFn = Callable[[str], HttpResponse]


def _default_http_get(url: str, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> HttpResponse:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = resp.read(MAX_PDF_BYTES + 1)
            if len(body) > MAX_PDF_BYTES:
                msg = f"Response from {url!r} exceeded maximum size of {MAX_PDF_BYTES} bytes."
                raise FetchError(msg)
            content_type = resp.headers.get("Content-Type", "")
            return HttpResponse(status_code=int(resp.status), body=body, content_type=content_type)
    except urllib.error.HTTPError as exc:
        return HttpResponse(status_code=int(exc.code), body=b"", content_type="")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        msg = f"Failed to fetch {url!r}: {exc}"
        raise FetchError(msg) from exc


def parse_arxiv_metadata_xml(xml_bytes: bytes, *, fallback: ParsedArxivInput) -> PaperMetadata:
    """Parse an arXiv Atom API XML payload into :class:`PaperMetadata`."""
    decoded = xml_bytes.decode("utf-8", errors="replace")
    if _XML_UNSAFE_DECL_RE.search(decoded):
        msg = "Rejected XML metadata containing unsafe DOCTYPE/ENTITY declaration."
        raise FetchError(msg)

    try:
        root = ET.fromstring(decoded)
    except ET.ParseError as exc:
        msg = f"Failed to parse arXiv Atom XML metadata: {exc}"
        raise FetchError(msg) from exc

    entry = root.find("atom:entry", _ATOM_NS)
    if entry is None:
        return PaperMetadata(
            arxiv_id=fallback.arxiv_id,
            base_id=fallback.base_id,
            version=fallback.version,
            title="",
            authors=(),
            summary="",
        )

    id_text = (entry.findtext("atom:id", default="", namespaces=_ATOM_NS) or "").strip()
    resolved_id = fallback.arxiv_id
    resolved_base = fallback.base_id
    resolved_version = fallback.version
    id_match = _VERSIONED_ID_RE.search(id_text)
    if id_match is not None:
        matched_base = id_match.group(1)
        matched_ver = id_match.group(2)
        if matched_base == fallback.base_id:
            resolved_base = matched_base
            if matched_ver is not None:
                resolved_version = int(matched_ver)
                resolved_id = f"{matched_base}v{resolved_version}"

    title = " ".join((entry.findtext("atom:title", default="", namespaces=_ATOM_NS) or "").split())
    summary = " ".join(
        (entry.findtext("atom:summary", default="", namespaces=_ATOM_NS) or "").split()
    )
    authors = tuple(
        " ".join((name.text or "").split())
        for name in entry.findall("atom:author/atom:name", _ATOM_NS)
        if (name.text or "").strip()
    )
    published = (entry.findtext("atom:published", default="", namespaces=_ATOM_NS) or "").strip()
    updated = (entry.findtext("atom:updated", default="", namespaces=_ATOM_NS) or "").strip()

    return PaperMetadata(
        arxiv_id=resolved_id,
        base_id=resolved_base,
        version=resolved_version,
        title=title,
        authors=authors,
        summary=summary,
        published=published or None,
        updated=updated or None,
    )


def _validate_member_name(name: str) -> PurePosixPath:
    if not name or "\x00" in name or "\\" in name:
        msg = f"Unsafe archive member path: {name!r}"
        raise ArchiveSecurityError(msg)
    posix = PurePosixPath(name)
    if posix.is_absolute() or name.startswith("/"):
        msg = f"Absolute path not allowed in archive: {name!r}"
        raise ArchiveSecurityError(msg)
    if any(part == ".." for part in posix.parts):
        msg = f"Path traversal not allowed in archive: {name!r}"
        raise ArchiveSecurityError(msg)
    return posix


def _bounded_gzip_decompress(data: bytes, *, max_bytes: int) -> bytes:
    with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as gz:
        out = gz.read(max_bytes + 1)
    if len(out) > max_bytes:
        msg = f"Decompressed gzip stream exceeds limit of {max_bytes} bytes."
        raise ArchiveSecurityError(msg)
    return out


def extract_safe_tex_files(
    data: bytes,
    *,
    max_files: int = MAX_ARCHIVE_FILES,
    max_single_bytes: int = MAX_SINGLE_TEX_BYTES,
    max_total_bytes: int = MAX_TOTAL_EXTRACTED_BYTES,
) -> dict[str, str]:
    """Safely extract ``.tex`` files from an untrusted arXiv tar/tar.gz/tex.gz payload.

    Rejects path traversal, absolute paths, symlinks, hardlinks, device nodes, and
    decompression bombs. Never writes arbitrary archive files to disk or executes code.
    """
    tex_files: dict[str, str] = {}
    total_bytes = 0

    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
            members = tf.getmembers()
            if len(members) > max_files:
                msg = f"Archive contains {len(members)} entries, exceeding limit of {max_files}."
                raise ArchiveSecurityError(msg)

            for member in members:
                if member.issym() or member.islnk():
                    msg = f"Symbolic or hard links are not allowed in archive: {member.name!r}"
                    raise ArchiveSecurityError(msg)
                if not member.isfile() and not member.isdir():
                    msg = f"Special archive entry not allowed: {member.name!r}"
                    raise ArchiveSecurityError(msg)
                safe_path = _validate_member_name(member.name)
                if member.isdir():
                    continue
                if safe_path.suffix.lower() != ".tex":
                    continue
                if member.size > max_single_bytes:
                    msg = (
                        f"Archive member {member.name!r} ({member.size} bytes) exceeds "
                        f"limit of {max_single_bytes} bytes."
                    )
                    raise ArchiveSecurityError(msg)

                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                raw = extracted.read(max_single_bytes + 1)
                if len(raw) > max_single_bytes:
                    msg = (
                        f"Extracted member {member.name!r} exceeds limit of "
                        f"{max_single_bytes} bytes."
                    )
                    raise ArchiveSecurityError(msg)
                total_bytes += len(raw)
                if total_bytes > max_total_bytes:
                    msg = f"Total extracted size exceeds limit of {max_total_bytes} bytes."
                    raise ArchiveSecurityError(msg)

                rel_name = safe_path.as_posix()
                tex_files[rel_name] = raw.decode("utf-8", errors="replace")
        return tex_files
    except tarfile.TarError:
        pass

    # Fallback: single gzipped .tex file (common for single-file arXiv submissions)
    if data.startswith(_GZIP_MAGIC):
        try:
            raw_tex = _bounded_gzip_decompress(data, max_bytes=max_single_bytes)
        except OSError:
            return {}
        decoded = raw_tex.decode("utf-8", errors="replace")
        if "\\begin{document}" in decoded or "\\begin{tabular" in decoded:
            return {"main.tex": decoded}
    return {}


class ArxivFetcher:
    """Fetches arXiv metadata and LaTeX source (with PDF fallback) using disk caching."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        min_request_interval_s: float = DEFAULT_MIN_REQUEST_INTERVAL_S,
        http_get: HttpGetFn | None = None,
        time_fn: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.min_request_interval_s = max(0.0, min_request_interval_s)
        self._http_get: HttpGetFn = http_get or _default_http_get
        self._time_fn: Callable[[], float] = time_fn or time.monotonic
        self._sleep_fn: Callable[[float], None] = sleep_fn or time.sleep
        self._last_request_at: float | None = None

    def cache_path_for(self, parsed: ParsedArxivInput) -> Path:
        """Return the cache directory keyed by ``arxiv_id`` (slash-safe) and version."""
        safe_base = parsed.base_id.replace("/", "_")
        version_tag = f"v{parsed.version}" if parsed.version is not None else "latest"
        return self.cache_dir / safe_base / version_tag

    def _live_get(self, url: str) -> HttpResponse:
        now = self._time_fn()
        if self._last_request_at is not None:
            elapsed = now - self._last_request_at
            remaining = self.min_request_interval_s - elapsed
            if remaining > 0:
                self._sleep_fn(remaining)
        response = self._http_get(url)
        self._last_request_at = self._time_fn()
        return response

    def _load_from_cache(self, entry_dir: Path) -> FetchedPaper | None:
        manifest_path = entry_dir / "manifest.json"
        metadata_path = entry_dir / "metadata.json"
        if not manifest_path.is_file() or not metadata_path.is_file():
            return None

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            meta_raw = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

        source_kind_raw = manifest.get("source_kind")
        if source_kind_raw not in {"latex", "pdf"}:
            return None
        source_kind: SourceKind = source_kind_raw

        metadata = PaperMetadata(
            arxiv_id=str(meta_raw["arxiv_id"]),
            base_id=str(meta_raw["base_id"]),
            version=meta_raw.get("version"),
            title=str(meta_raw.get("title", "")),
            authors=tuple(str(a) for a in meta_raw.get("authors", [])),
            summary=str(meta_raw.get("summary", "")),
            published=meta_raw.get("published"),
            updated=meta_raw.get("updated"),
        )

        if source_kind == "latex":
            tex_dir = entry_dir / "tex"
            if not tex_dir.is_dir():
                return None
            tex_files: dict[str, str] = {}
            for rel_name in manifest.get("tex_files", []):
                safe_rel = _validate_member_name(str(rel_name))
                file_path = tex_dir / Path(*safe_rel.parts)
                if not file_path.is_file():
                    return None
                tex_files[safe_rel.as_posix()] = file_path.read_text(encoding="utf-8")
            if not tex_files:
                return None
            return FetchedPaper(
                metadata=metadata,
                source_kind="latex",
                tex_files=tex_files,
                pdf_path=None,
                cache_dir=entry_dir,
                from_cache=True,
            )

        pdf_path = entry_dir / "paper.pdf"
        if not pdf_path.is_file():
            return None
        return FetchedPaper(
            metadata=metadata,
            source_kind="pdf",
            tex_files={},
            pdf_path=pdf_path,
            cache_dir=entry_dir,
            from_cache=True,
        )

    def _save_to_cache(
        self,
        entry_dir: Path,
        *,
        metadata: PaperMetadata,
        source_kind: SourceKind,
        tex_files: dict[str, str],
        raw_archive: bytes | None,
        pdf_bytes: bytes | None,
    ) -> Path | None:
        entry_dir.mkdir(parents=True, exist_ok=True)
        meta_payload = {
            "arxiv_id": metadata.arxiv_id,
            "base_id": metadata.base_id,
            "version": metadata.version,
            "title": metadata.title,
            "authors": list(metadata.authors),
            "summary": metadata.summary,
            "published": metadata.published,
            "updated": metadata.updated,
        }
        (entry_dir / "metadata.json").write_text(
            json.dumps(meta_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )

        pdf_path: Path | None = None
        if source_kind == "latex":
            if raw_archive is not None:
                (entry_dir / "source.tar.gz").write_bytes(raw_archive)
            tex_dir = entry_dir / "tex"
            tex_dir.mkdir(parents=True, exist_ok=True)
            for rel_name, content in sorted(tex_files.items()):
                safe_rel = _validate_member_name(rel_name)
                dest = tex_dir / Path(*safe_rel.parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
        else:
            if pdf_bytes is None:
                msg = "Cannot cache PDF paper without pdf_bytes."
                raise FetchError(msg)
            pdf_path = entry_dir / "paper.pdf"
            pdf_path.write_bytes(pdf_bytes)

        manifest_format: Literal["latex", "pdf"] = source_kind
        manifest = {
            "arxiv_id": metadata.arxiv_id,
            "base_id": metadata.base_id,
            "version": metadata.version,
            "source_kind": manifest_format,
            "tex_files": sorted(tex_files.keys()),
            "fetched_at": datetime.now(UTC).isoformat(),
        }
        (entry_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return pdf_path

    def fetch(self, raw_input: str, *, force_refresh: bool = False) -> FetchedPaper:
        """Fetch an arXiv paper (metadata + LaTeX source, PDF fallback) with disk caching."""
        parsed = parse_arxiv_input(raw_input)
        entry_dir = self.cache_path_for(parsed)

        if not force_refresh:
            cached = self._load_from_cache(entry_dir)
            if cached is not None:
                return cached

        meta_url = f"{ARXIV_API_BASE_URL}?id_list={parsed.arxiv_id}"
        meta_resp = self._live_get(meta_url)
        if meta_resp.status_code != 200:
            msg = (
                f"Failed to fetch metadata for {parsed.arxiv_id!r} "
                f"(HTTP {meta_resp.status_code})."
            )
            raise FetchError(msg)
        metadata = parse_arxiv_metadata_xml(meta_resp.body, fallback=parsed)

        source_kind: SourceKind = "pdf"
        tex_files: dict[str, str] = {}
        raw_archive: bytes | None = None
        pdf_bytes: bytes | None = None

        eprint_resp: HttpResponse | None = None
        try:
            eprint_resp = self._live_get(parsed.eprint_url)
        except FetchError:
            eprint_resp = None

        if eprint_resp is not None and eprint_resp.status_code == 200 and eprint_resp.body:
            if eprint_resp.body.startswith(_PDF_MAGIC):
                source_kind = "pdf"
                pdf_bytes = eprint_resp.body
            else:
                extracted = extract_safe_tex_files(eprint_resp.body)
                if extracted:
                    source_kind = "latex"
                    tex_files = extracted
                    raw_archive = eprint_resp.body

        if source_kind == "pdf" and pdf_bytes is None:
            pdf_resp = self._live_get(parsed.pdf_url)
            if pdf_resp.status_code != 200:
                msg = (
                    f"Failed to fetch PDF fallback for {parsed.arxiv_id!r} "
                    f"(HTTP {pdf_resp.status_code})."
                )
                raise FetchError(msg)
            if not pdf_resp.body.startswith(_PDF_MAGIC):
                msg = f"Response from {parsed.pdf_url!r} is not a valid PDF."
                raise FetchError(msg)
            pdf_bytes = pdf_resp.body

        pdf_path = self._save_to_cache(
            entry_dir,
            metadata=metadata,
            source_kind=source_kind,
            tex_files=tex_files,
            raw_archive=raw_archive,
            pdf_bytes=pdf_bytes,
        )

        return FetchedPaper(
            metadata=metadata,
            source_kind=source_kind,
            tex_files=tex_files,
            pdf_path=pdf_path,
            cache_dir=entry_dir,
            from_cache=False,
        )
