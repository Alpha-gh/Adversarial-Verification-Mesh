"""Deterministic GitHub repository link extractor and official-repo ranker."""

from __future__ import annotations

import re
from collections.abc import Sequence

from mesh.ingest.github_guard import InvalidGitHubRepoError, parse_github_repo_url
from mesh.ingest.models import LinkSource, ParsedGitHubRepo, RepoCandidate, RepoLinkHit

_URL_CANDIDATE_RE = re.compile(
    r"(?P<url>https?://github\.com/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+(?:/[^\s<>\"'()\[\]{}]*)?)",
    re.IGNORECASE,
)
_BARE_GITHUB_RE = re.compile(
    r"(?<![/@\w.])github\.com/(?P<owner>[A-Za-z0-9_.\-]+)/(?P<repo>[A-Za-z0-9_.\-]+)",
    re.IGNORECASE,
)
_TRAILING_PUNCT = ".,;:!?)]}>'\""

_SOURCE_WEIGHTS: dict[LinkSource, float] = {
    "abstract": 3.0,
    "footnote": 3.0,
    "body": 1.0,
    "readme": 0.5,
}
_SOURCE_PRIORITY: dict[LinkSource, int] = {
    "abstract": 0,
    "footnote": 1,
    "body": 2,
    "readme": 3,
}

_POSITIVE_CUES = (
    "our code",
    "official implementation",
    "official repo",
    "official code",
    "code is available",
    "code available",
    "source code",
    "we release",
    "released at",
    "reproduc",
    "project page",
    "implementation is available",
    "our implementation",
)
_NEGATIVE_CUES = (
    "based on",
    "adapted from",
    "built on",
    "baseline",
    "inspired by",
    "compare with",
    "compared with",
    "borrowed from",
    "fork of",
    "we use",
    "pretrained from",
    "dataset from",
    "credit to",
    "acknowledg",
    "following",
)
_GENERIC_FRAMEWORKS = frozenset(
    {
        "pytorch/pytorch",
        "tensorflow/tensorflow",
        "huggingface/transformers",
        "huggingface/diffusers",
        "huggingface/datasets",
        "huggingface/accelerate",
        "facebookresearch/detectron2",
        "facebookresearch/fairseq",
        "google-research/bert",
        "openai/clip",
        "scikit-learn/scikit-learn",
        "numpy/numpy",
        "pandas-dev/pandas",
        "scipy/scipy",
        "matplotlib/matplotlib",
        "mlflow/mlflow",
        "wandb/wandb",
        "tqdm/tqdm",
        "lightning-ai/pytorch-lightning",
        "pytorchlightning/pytorch-lightning",
        "timm/timm",
        "rwightman/pytorch-image-models",
    }
)
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "learning",
        "model",
        "models",
        "neural",
        "of",
        "on",
        "or",
        "paper",
        "the",
        "to",
        "via",
        "with",
        "code",
        "repo",
        "github",
        "official",
        "pytorch",
        "tensorflow",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_CONTEXT_WINDOW = 120


def _strip_repo_subpath(url: str) -> str:
    cleaned = url.rstrip(_TRAILING_PUNCT)
    # Collapse e.g. https://github.com/org/repo/tree/main/src -> https://github.com/org/repo
    scheme_sep = cleaned.find("://")
    if scheme_sep == -1:
        return cleaned
    path_start = cleaned.find("/", scheme_sep + 3)
    if path_start == -1:
        return cleaned
    parts = [p for p in cleaned[path_start:].split("/") if p]
    if len(parts) < 2:
        return cleaned
    owner, repo = parts[0], parts[1]
    return f"https://github.com/{owner}/{repo}"


def _context_around(text: str, start: int, end: int) -> str:
    lo = max(0, start - _CONTEXT_WINDOW)
    hi = min(len(text), end + _CONTEXT_WINDOW)
    return " ".join(text[lo:hi].split())


def extract_github_links(text: str, *, source: LinkSource) -> list[RepoLinkHit]:
    """Extract normalized public GitHub repo links from a block of text."""
    if not text:
        return []

    hits: list[RepoLinkHit] = []
    seen_spans: list[tuple[int, int]] = []

    for match in _URL_CANDIDATE_RE.finditer(text):
        raw_url = _strip_repo_subpath(match.group("url"))
        try:
            parsed = parse_github_repo_url(raw_url)
        except InvalidGitHubRepoError:
            continue
        seen_spans.append((match.start(), match.end()))
        hits.append(
            RepoLinkHit(
                url=parsed.canonical_url,
                slug=parsed.slug,
                source=source,
                context=_context_around(text, match.start(), match.end()),
                position=match.start(),
            )
        )

    for match in _BARE_GITHUB_RE.finditer(text):
        if any(s <= match.start() < e for s, e in seen_spans):
            continue
        owner = match.group("owner")
        repo = match.group("repo").rstrip(_TRAILING_PUNCT)
        raw_url = f"https://github.com/{owner}/{repo}"
        try:
            parsed = parse_github_repo_url(raw_url)
        except InvalidGitHubRepoError:
            continue
        hits.append(
            RepoLinkHit(
                url=parsed.canonical_url,
                slug=parsed.slug,
                source=source,
                context=_context_around(text, match.start(), match.end()),
                position=match.start(),
            )
        )

    hits.sort(key=lambda h: h.position)
    return hits


def _title_tokens(paper_title: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall(paper_title.lower()) if tok not in _STOPWORDS}


def rank_repo_candidates(
    *,
    abstract: str = "",
    footnotes: Sequence[str] = (),
    body: str = "",
    readme: str = "",
    paper_title: str = "",
) -> list[RepoCandidate]:
    """Extract and deterministically rank candidate GitHub repos from paper text."""
    all_hits: list[RepoLinkHit] = []
    all_hits.extend(extract_github_links(abstract, source="abstract"))
    for note in footnotes:
        all_hits.extend(extract_github_links(note, source="footnote"))
    all_hits.extend(extract_github_links(body, source="body"))
    all_hits.extend(extract_github_links(readme, source="readme"))

    if not all_hits:
        return []

    grouped: dict[str, list[RepoLinkHit]] = {}
    first_index: dict[str, int] = {}
    parsed_by_key: dict[str, ParsedGitHubRepo] = {}

    for idx, hit in enumerate(all_hits):
        key = hit.slug.lower()
        grouped.setdefault(key, []).append(hit)
        first_index.setdefault(key, idx)
        if key not in parsed_by_key:
            parsed_by_key[key] = parse_github_repo_url(hit.url)

    title_toks = _title_tokens(paper_title)
    candidates: list[RepoCandidate] = []

    for key, hits in grouped.items():
        parsed = parsed_by_key[key]
        score = 0.0
        reasons: list[str] = []
        unique_sources = tuple(
            sorted({h.source for h in hits}, key=lambda s: _SOURCE_PRIORITY[s])
        )

        # Best source weight (do not inflate score just because a README links a repo twice)
        best_source = unique_sources[0]
        src_weight = _SOURCE_WEIGHTS[best_source]
        score += src_weight
        reasons.append(f"source:{best_source}(+{src_weight:.1f})")

        # Context cues across hits
        saw_positive = False
        saw_negative = False
        for hit in hits:
            ctx = hit.context.lower()
            if not saw_positive and any(cue in ctx for cue in _POSITIVE_CUES):
                score += 4.0
                reasons.append("official_cue(+4.0)")
                saw_positive = True
            if not saw_negative and any(cue in ctx for cue in _NEGATIVE_CUES):
                score -= 3.0
                reasons.append("unrelated_cue(-3.0)")
                saw_negative = True

        # Title token overlap with owner/repo name
        if title_toks:
            normalized_slug = key.replace("/", " ").replace("-", " ").replace("_", " ")
            slug_toks = set(_TOKEN_RE.findall(normalized_slug))
            overlap = sorted(title_toks & slug_toks)
            if overlap:
                bonus = min(6.0, 2.0 * len(overlap))
                score += bonus
                reasons.append(f"title_match:{','.join(overlap)}(+{bonus:.1f})")

        # Generic ML framework penalty
        if key in _GENERIC_FRAMEWORKS:
            score -= 4.0
            reasons.append("generic_framework(-4.0)")

        candidates.append(
            RepoCandidate(
                repo=parsed,
                score=score,
                reasons=tuple(reasons),
                sources=unique_sources,
                hit_count=len(hits),
            )
        )

    candidates.sort(
        key=lambda c: (
            -c.score,
            _SOURCE_PRIORITY[c.sources[0]],
            first_index[c.repo.slug.lower()],
            c.repo.slug.lower(),
        )
    )
    return candidates


def find_official_repo(
    *,
    abstract: str = "",
    footnotes: Sequence[str] = (),
    body: str = "",
    readme: str = "",
    paper_title: str = "",
    min_score: float = 0.01,
) -> RepoCandidate | None:
    """Return the highest-ranked official GitHub repo candidate, or ``None``."""
    candidates = rank_repo_candidates(
        abstract=abstract,
        footnotes=footnotes,
        body=body,
        readme=readme,
        paper_title=paper_title,
    )
    if not candidates:
        return None
    top = candidates[0]
    if top.score < min_score:
        return None
    return top
