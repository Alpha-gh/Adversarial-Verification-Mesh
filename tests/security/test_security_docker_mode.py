# Stage 2 · Security & mutation tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Offline regression tests for Security suite strict Docker test mode and diagnostics."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docker.errors import DockerException

_CONFTEST_PATH = Path(__file__).with_name("conftest.py")


def _load_conftest() -> Any:
    spec = importlib.util.spec_from_file_location("security_conftest_under_test", _CONFTEST_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_item(*keywords: str) -> Any:
    return SimpleNamespace(keywords={k: True for k in keywords})


def test_strict_mode_env_var_matching() -> None:
    conftest_mod = _load_conftest()
    assert conftest_mod.is_strict_docker_required({}) is False
    assert conftest_mod.is_strict_docker_required({"MESH_REQUIRE_DOCKER": "0"}) is False
    assert conftest_mod.is_strict_docker_required({"MESH_REQUIRE_DOCKER": "true"}) is False
    assert conftest_mod.is_strict_docker_required({"MESH_REQUIRE_DOCKER": "yes"}) is False
    assert conftest_mod.is_strict_docker_required({"MESH_REQUIRE_DOCKER": "1"}) is True


@pytest.mark.parametrize("env_val", [None, "0", "true", "yes"])
def test_default_mode_skips_when_docker_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    env_val: str | None,
) -> None:
    conftest_mod = _load_conftest()
    conftest_mod.clear_docker_availability_cache()
    if env_val is None:
        monkeypatch.delenv("MESH_REQUIRE_DOCKER", raising=False)
    else:
        monkeypatch.setenv("MESH_REQUIRE_DOCKER", env_val)
    monkeypatch.setattr(conftest_mod, "is_docker_available", lambda: False)

    with pytest.raises(pytest.skip.Exception, match="Docker daemon is not available"):
        conftest_mod.pytest_runtest_setup(_make_item("docker"))


def test_strict_mode_fails_with_redacted_diagnostics_when_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    conftest_mod = _load_conftest()
    conftest_mod.clear_docker_availability_cache()
    monkeypatch.setenv("MESH_REQUIRE_DOCKER", "1")
    monkeypatch.setenv(
        "DOCKER_HOST",
        "https://alice:topsecretpass@docker.example.com:2376/v1?token=mysecrettoken",
    )
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    def _boom(**_kwargs: Any) -> Any:
        raise DockerException(
            "failed connecting to https://bob:otherpass@docker.example.com:2376 token=leakme"
        )

    monkeypatch.setattr(conftest_mod.docker, "from_env", _boom)

    with pytest.raises(pytest.fail.Exception) as exc_info:
        conftest_mod.pytest_runtest_setup(_make_item("docker"))

    msg = str(exc_info.value)
    assert "MESH_REQUIRE_DOCKER=1" in msg
    assert "https://***@docker.example.com:2376/v1?<redacted>" in msg
    assert "alice" not in msg
    assert "topsecretpass" not in msg
    assert "mysecrettoken" not in msg
    assert "bob" not in msg
    assert "otherpass" not in msg
    assert "leakme" not in msg
    assert f"rootless_socket={tmp_path / 'docker.sock'}" in msg


def test_strict_mode_and_default_mode_allow_when_docker_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conftest_mod = _load_conftest()
    conftest_mod.clear_docker_availability_cache()
    monkeypatch.setattr(conftest_mod, "is_docker_available", lambda: True)

    monkeypatch.delenv("MESH_REQUIRE_DOCKER", raising=False)
    conftest_mod.pytest_runtest_setup(_make_item("docker"))

    monkeypatch.setenv("MESH_REQUIRE_DOCKER", "1")
    conftest_mod.pytest_runtest_setup(_make_item("docker"))


def test_non_docker_tests_unaffected_under_strict_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conftest_mod = _load_conftest()
    monkeypatch.setenv("MESH_REQUIRE_DOCKER", "1")
    monkeypatch.setattr(
        conftest_mod,
        "is_docker_available",
        lambda: (_ for _ in ()).throw(AssertionError("should not probe docker")),
    )
    conftest_mod.pytest_runtest_setup(_make_item("unit"))


def test_docker_availability_cache_isolation_across_env_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conftest_mod = _load_conftest()
    conftest_mod.clear_docker_availability_cache()
    calls: list[str | None] = []

    class _FakeClient:
        def __init__(self, ok: bool) -> None:
            self._ok = ok
            self.closed = False

        def ping(self) -> bool:
            if not self._ok:
                raise DockerException("unreachable")
            return True

        def close(self) -> None:
            self.closed = True

    def _from_env(**_kwargs: Any) -> _FakeClient:
        import os

        host = os.environ.get("DOCKER_HOST")
        calls.append(host)
        return _FakeClient(ok=(host == "unix:///run/user/1234/docker.sock"))

    monkeypatch.setattr(conftest_mod.docker, "from_env", _from_env)

    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    assert conftest_mod.is_docker_available() is False
    # Changing DOCKER_HOST invalidates cache key automatically
    monkeypatch.setenv("DOCKER_HOST", "unix:///run/user/1234/docker.sock")
    assert conftest_mod.is_docker_available() is True
    assert calls == ["unix:///var/run/docker.sock", "unix:///run/user/1234/docker.sock"]

    conftest_mod.clear_docker_availability_cache()
    assert conftest_mod.is_docker_available() is True
    assert len(calls) == 3


def test_endpoint_redaction_and_rootless_hint(tmp_path: Path) -> None:
    conftest_mod = _load_conftest()
    sock = tmp_path / "docker.sock"
    sock.write_text("", encoding="utf-8")

    desc_unset = conftest_mod.describe_docker_endpoint({"XDG_RUNTIME_DIR": str(tmp_path)})
    assert "DOCKER_HOST unset" in desc_unset
    assert f"rootless_socket={sock} (exists)" in desc_unset
    assert "export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock" in desc_unset

    desc_ssh = conftest_mod.describe_docker_endpoint({"DOCKER_HOST": "ssh://deploy@vm-host:2222"})
    assert "ssh://***@vm-host:2222" in desc_ssh
    assert "deploy" not in desc_ssh
