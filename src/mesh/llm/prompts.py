"""Versioned prompt loading and deterministic SHA-256 prompt hashing."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from mesh.llm.errors import LLMConfigError
from mesh.llm.models import LLMRequest, PromptTemplate

PROMPTS_DIR = Path(__file__).parent / "prompts"
_SAFE_SEGMENT_RE = re.compile(r"^[a-zA-Z0-9_\-]+$")


def load_prompt(name: str, version: str, *, prompts_dir: Path | None = None) -> PromptTemplate:
    """Load a versioned prompt text file ``<name>_<version>.txt`` safely."""
    if not _SAFE_SEGMENT_RE.match(name) or not _SAFE_SEGMENT_RE.match(version):
        msg = f"Invalid prompt name or version: name={name!r}, version={version!r}."
        raise LLMConfigError(msg)

    base_dir = (prompts_dir or PROMPTS_DIR).resolve()
    filename = f"{name}_{version}.txt"
    path = (base_dir / filename).resolve()
    if path.parent != base_dir or not path.is_file():
        msg = f"Prompt template not found: {filename!r} under {base_dir}."
        raise LLMConfigError(msg)

    text = path.read_text(encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return PromptTemplate(name=name, version=version, text=text, sha256=digest)


def render_prompt(template: PromptTemplate, replacements: Mapping[str, str]) -> str:
    """Substitute ``{{key}}`` placeholders using safe literal replacement.

    Avoids ``str.format`` so JSON braces inside prompt templates or untrusted data
    cannot trigger formatting errors or attribute lookups.
    """
    rendered = template.text
    for key, value in replacements.items():
        rendered = rendered.replace(f"{{{{{key}}}}}", value)
    return rendered


def canonical_json(value: Any) -> str:
    """Serialize a JSON-compatible object deterministically for hashing."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_prompt_hash(request: LLMRequest, *, temperature: float = 0.0) -> str:
    """Compute a deterministic SHA-256 hex digest for an ``LLMRequest``."""
    payload = {
        "prompt_name": request.prompt_name,
        "prompt_version": request.prompt_version,
        "system_instruction": request.system_instruction,
        "user_prompt": request.user_prompt,
        "response_schema": request.response_schema,
        "temperature": temperature,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def combine_prompt_hashes(hashes: Sequence[str]) -> str:
    """Return the exact hash for a single prompt, or SHA-256 of sorted distinct hashes."""
    unique = sorted(set(hashes))
    if not unique:
        return ""
    if len(unique) == 1:
        return unique[0]
    joined = "|".join(unique)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()
