"""Disk cache (keyed by model + prompt hash) and record/replay cassette storage."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mesh.llm.errors import CassetteMissError
from mesh.llm.models import LLMUsage

_SAFE_MODEL_RE = re.compile(r"[^A-Za-z0-9._\-]")


def _sanitize_model_dirname(model: str) -> str:
    cleaned = _SAFE_MODEL_RE.sub("_", model).strip("._")
    return cleaned or "unknown-model"


@dataclass(frozen=True)
class StoredLLMRecord:
    """Serialized cache or cassette entry (never stores API keys or auth headers)."""

    model: str
    prompt_hash: str
    raw_text: str
    usage: LLMUsage
    prompt_name: str | None = None
    prompt_version: str | None = None
    source_hash: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "raw_text": self.raw_text,
            "prompt_name": self.prompt_name,
            "prompt_version": self.prompt_version,
            "source_hash": self.source_hash,
            "usage": {
                "prompt_tokens": self.usage.prompt_tokens,
                "completion_tokens": self.usage.completion_tokens,
                "total_tokens": self.usage.total_tokens,
                "cost": self.usage.cost,
            },
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> StoredLLMRecord:
        usage_raw = payload.get("usage")
        if isinstance(usage_raw, dict):
            usage = LLMUsage(
                prompt_tokens=int(usage_raw.get("prompt_tokens", 0)),
                completion_tokens=int(usage_raw.get("completion_tokens", 0)),
                total_tokens=int(usage_raw.get("total_tokens", 0)),
                cost=float(usage_raw.get("cost", 0.0)),
            )
        else:
            usage = LLMUsage()
        prompt_name = payload.get("prompt_name")
        prompt_version = payload.get("prompt_version")
        source_hash = payload.get("source_hash")
        return cls(
            model=str(payload["model"]),
            prompt_hash=str(payload["prompt_hash"]),
            raw_text=str(payload["raw_text"]),
            usage=usage,
            prompt_name=str(prompt_name) if prompt_name is not None else None,
            prompt_version=str(prompt_version) if prompt_version is not None else None,
            source_hash=str(source_hash) if source_hash is not None else None,
        )


class DiskLLMCache:
    """On-disk JSON cache keyed by ``(model, prompt_hash)``."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir)

    def _entry_path(self, model: str, prompt_hash: str) -> Path:
        safe_model = _sanitize_model_dirname(model)
        safe_hash = _SAFE_MODEL_RE.sub("_", prompt_hash)
        return self.cache_dir / safe_model / f"{safe_hash}.json"

    def get(self, model: str, prompt_hash: str) -> StoredLLMRecord | None:
        path = self._entry_path(model, prompt_hash)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        try:
            return StoredLLMRecord.from_dict(payload)
        except (KeyError, TypeError, ValueError):
            return None

    def put(self, record: StoredLLMRecord) -> Path:
        path = self._entry_path(record.model, record.prompt_hash)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(record.to_dict(), indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return path

    def delete_by_source_hash(self, source_hash: str) -> int:
        """Delete all cached LLM responses matching ``source_hash`` (case-insensitive)."""
        target = source_hash.strip().lower()
        if not target or not self.cache_dir.is_dir():
            return 0
        deleted = 0
        for path in sorted(self.cache_dir.rglob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            entry_hash = payload.get("source_hash")
            if isinstance(entry_hash, str) and entry_hash.strip().lower() == target:
                try:
                    path.unlink()
                    deleted += 1
                except OSError:
                    continue
        return deleted


def delete_cached_responses_for_hash(cache_dir: Path, source_hash: str) -> int:
    """Remove all cached LLM responses tagged with the given file SHA-256 hash."""
    return DiskLLMCache(cache_dir).delete_by_source_hash(source_hash)


class CassetteStore:
    """Deterministic JSON cassette file for offline record/replay tests."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    @staticmethod
    def _key(model: str, prompt_hash: str) -> str:
        return f"{model}:{prompt_hash}"

    def _load_all(self) -> dict[str, dict[str, Any]]:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): v for k, v in raw.items() if isinstance(v, dict)}

    def get(self, model: str, prompt_hash: str) -> StoredLLMRecord:
        entries = self._load_all()
        key = self._key(model, prompt_hash)
        payload = entries.get(key)
        if payload is None:
            msg = (
                f"No recorded cassette entry for model={model!r}, prompt_hash={prompt_hash!r} "
                f"in {self.path}."
            )
            raise CassetteMissError(msg)
        return StoredLLMRecord.from_dict(payload)

    def put(self, record: StoredLLMRecord) -> None:
        entries = self._load_all()
        key = self._key(record.model, record.prompt_hash)
        entries[key] = record.to_dict()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(entries, indent=2, sort_keys=True),
            encoding="utf-8",
        )
