# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Offline regression tests for Stage 2 strict Docker test mode and diagnostics."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docker.errors import DockerException

_CONFTEST_PATH = Path(__file__).with_name("conftest.py")


def _load_conftest() -> Any:
    spec = importlib.util.spec_from_file_location("stage2_conftest_under_test", _CONFTEST_PATH)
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



def _load_sandbox_docker_mod() -> Any:
    path = Path(__file__).with_name("test_sandbox_docker.py")
    spec = importlib.util.spec_from_file_location("stage2_sandbox_docker_helpers", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_docker_test_mem_mb_validation_and_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_sandbox_docker_mod()

    monkeypatch.delenv("MESH_DOCKER_TEST_MEM_MB", raising=False)
    assert mod._resolve_docker_test_mem_mb() == 1024
    res_default = mod._docker_test_resources()
    assert res_default.mem_limit == 1024 * 1024 * 1024
    assert res_default.memswap_limit == 1024 * 1024 * 1024
    assert res_default.pids_limit == 256
    assert res_default.nano_cpus == 2_000_000_000

    monkeypatch.setenv("MESH_DOCKER_TEST_MEM_MB", "512")
    assert mod._resolve_docker_test_mem_mb() == 512
    res_512 = mod._docker_test_resources()
    assert res_512.mem_limit == 512 * 1024 * 1024
    assert res_512.memswap_limit == 512 * 1024 * 1024

    for bad in ("", "   ", "0", "-1", "abc", "12.5"):
        monkeypatch.setenv("MESH_DOCKER_TEST_MEM_MB", bad)
        with pytest.raises(ValueError, match="MESH_DOCKER_TEST_MEM_MB"):
            mod._resolve_docker_test_mem_mb()
