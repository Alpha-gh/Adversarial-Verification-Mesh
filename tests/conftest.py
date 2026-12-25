"""Root pytest configuration shared across all test suites."""

from __future__ import annotations

import os

import pytest

_CLEARED_PREFIXES: tuple[str, ...] = ("MESH_", "GEMINI_")
_CLEARED_EXACT: frozenset[str] = frozenset({"GITHUB_TOKEN"})


def _should_clear_env_var(name: str) -> bool:
    return name.startswith(_CLEARED_PREFIXES) or name in _CLEARED_EXACT


@pytest.fixture(autouse=True)
def _isolate_mesh_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear ambient MESH_*, GEMINI_*, and GITHUB_TOKEN env vars for every test.

    Tests that need any of these variables must set them explicitly (for example
    with ``monkeypatch.setenv``). ``monkeypatch`` automatically restores the
    original environment after each test finishes.
    """
    for name in list(os.environ):
        if _should_clear_env_var(name):
            monkeypatch.delenv(name, raising=False)
