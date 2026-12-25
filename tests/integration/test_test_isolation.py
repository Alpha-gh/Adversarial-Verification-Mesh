"""Tests verifying root pytest environment-variable isolation (tests/conftest.py)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

_PROBE_FLAG = "_MESH_ISOLATION_PROBE_ACTIVE"
_CONFTEST_PATH = Path(__file__).resolve().parents[1] / "conftest.py"

_ISOLATED_VARS = (
    "MESH_RUNNER",
    "MESH_EXTRACTOR",
    "MESH_CUSTOM_FLAG",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "GITHUB_TOKEN",
)


def _load_root_conftest_helper():
    spec = importlib.util.spec_from_file_location("mesh_root_conftest", _CONFTEST_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._should_clear_env_var


def test_env_vars_are_cleared_during_test() -> None:
    """Ambient MESH_*, GEMINI_*, and GITHUB_TOKEN variables must not leak into tests."""
    present = [name for name in _ISOLATED_VARS if name in os.environ]
    assert present == []
    assert [k for k in os.environ if k.startswith(("MESH_", "GEMINI_"))] == []
    assert "GITHUB_TOKEN" not in os.environ


def test_isolate_mesh_env_restores_original_values_after_undo() -> None:
    """Deleting via pytest.MonkeyPatch restores all cleared variables on undo."""
    mp_outer = pytest.MonkeyPatch()
    mp_outer.setenv("MESH_RUNNER", "sandbox")
    mp_outer.setenv("GEMINI_API_KEY", "dummy-key-value")
    mp_outer.setenv("GITHUB_TOKEN", "dummy-token-value")
    try:
        should_clear = _load_root_conftest_helper()

        mp_inner = pytest.MonkeyPatch()
        for name in list(os.environ):
            if should_clear(name):
                mp_inner.delenv(name, raising=False)

        assert "MESH_RUNNER" not in os.environ
        assert "GEMINI_API_KEY" not in os.environ
        assert "GITHUB_TOKEN" not in os.environ

        mp_inner.undo()
        assert os.environ["MESH_RUNNER"] == "sandbox"
        assert os.environ["GEMINI_API_KEY"] == "dummy-key-value"
        assert os.environ["GITHUB_TOKEN"] == "dummy-token-value"
    finally:
        mp_outer.undo()


def test_root_conftest_clears_shell_env_in_subprocess() -> None:
    """Running pytest with MESH_RUNNER=sandbox in the shell still isolates the test."""
    if os.environ.get(_PROBE_FLAG) == "1":
        return

    env = os.environ.copy()
    env[_PROBE_FLAG] = "1"
    env["MESH_RUNNER"] = "sandbox"
    env["MESH_EXTRACTOR"] = "real"
    env["GEMINI_API_KEY"] = "dummy-key-value"
    env["GITHUB_TOKEN"] = "dummy-token-value"

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/integration/test_test_isolation.py::test_env_vars_are_cleared_during_test",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60.0,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
