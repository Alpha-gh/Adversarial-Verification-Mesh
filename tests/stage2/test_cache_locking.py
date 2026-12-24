"""Cross-process file locking tests for mesh.runner.cache on Windows and POSIX."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from mesh.runner.cache import DependencyCache, _advisory_lock

_HOLD_LOCK_SCRIPT = """
import sys
from pathlib import Path
from mesh.runner.cache import _advisory_lock

lock_path = Path(sys.argv[1])
release_flag = Path(sys.argv[2])
with _advisory_lock(lock_path):
    print("LOCKED", flush=True)
    while not release_flag.exists():
        import time
        time.sleep(0.02)
print("RELEASED", flush=True)
"""


def test_cross_process_staging_lock_blocks_and_reports_locked(tmp_path: Path) -> None:
    cache = DependencyCache(tmp_path / "cache")
    stage_name = "active-stage"
    lock_path = cache._staging_lock_path(stage_name)
    release_flag = tmp_path / "release.flag"

    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLD_LOCK_SCRIPT, str(lock_path), str(release_flag)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        ready = proc.stdout.readline().strip()
        assert ready == "LOCKED", f"child stderr: {proc.stderr.read() if proc.stderr else ''}"

        # Another process holds the OS lock, so _is_staging_dir_locked must report True.
        assert cache._is_staging_dir_locked(stage_name) is True

        # Release the child after a short delay and confirm blocking acquire waited.
        started = time.monotonic()

        def _release_soon() -> None:
            time.sleep(0.25)
            release_flag.write_text("go", encoding="utf-8")

        import threading

        releaser = threading.Thread(target=_release_soon, daemon=True)
        releaser.start()
        with _advisory_lock(lock_path):
            waited_s = time.monotonic() - started
        releaser.join(timeout=2.0)

        assert waited_s >= 0.2
        assert proc.wait(timeout=5.0) == 0
        assert cache._is_staging_dir_locked(stage_name) is False
    finally:
        release_flag.write_text("go", encoding="utf-8")
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)


def test_is_staging_dir_locked_fails_closed_on_unexpected_oserror(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import mesh.runner.cache as cache_mod

    cache = DependencyCache(tmp_path / "cache")
    stage_name = "active-unexpected-err"
    stage_dir = cache.staging_dir / stage_name
    stage_dir.mkdir(parents=True)
    marker = stage_dir / "in-progress.bin"
    marker.write_bytes(b"busy")
    lock_path = cache._staging_lock_path(stage_name)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_bytes(b"")

    def _boom_lock(_handle: Any) -> bool:
        raise OSError(5, "unexpected i/o failure")

    monkeypatch.setattr(cache_mod, "_try_lock_file_nonblocking", _boom_lock)
    assert cache._is_staging_dir_locked(stage_name) is True
    cache.clear()
    assert stage_dir.exists()
    assert marker.read_bytes() == b"busy"

    # Unexpected OSError opening the lock file also fails closed.
    monkeypatch.undo()
    real_open = Path.open

    def _boom_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == lock_path:
            raise PermissionError(13, "unexpected permission error")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _boom_open)
    assert cache._is_staging_dir_locked(stage_name) is True
    assert stage_dir.exists()


def test_is_staging_dir_locked_preserves_file_not_found_without_phantom_file(
    tmp_path: Path, monkeypatch: Any
) -> None:
    cache = DependencyCache(tmp_path / "cache")
    stage_name = "missing-lock-stage"
    stage_dir = cache.staging_dir / stage_name
    stage_dir.mkdir(parents=True)
    lock_path = cache._staging_lock_path(stage_name)

    assert not lock_path.exists()
    assert cache._is_staging_dir_locked(stage_name) is False
    # Opening with r+b must not create a phantom zero-byte lock file on miss.
    assert not lock_path.exists()

    # FileNotFoundError during concurrent unlink also reports unlocked False.
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_bytes(b"")
    real_open = Path.open

    def _vanished_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == lock_path:
            raise FileNotFoundError(2, "vanished concurrently")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _vanished_open)
    assert cache._is_staging_dir_locked(stage_name) is False


def test_posix_nonblocking_lock_handles_contention_and_unexpected_error(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import errno

    import mesh.runner.cache as cache_mod

    if sys.platform == "win32":
        return

    import fcntl

    target = tmp_path / "probe.lock"
    target.write_bytes(b"")

    with target.open("r+b") as handle:
        for err in (errno.EAGAIN, errno.EACCES):
            monkeypatch.setattr(
                fcntl,
                "flock",
                lambda _fd, _op, e=err: (_ for _ in ()).throw(OSError(e, "busy")),
            )
            assert cache_mod._try_lock_file_nonblocking(handle) is False

        monkeypatch.setattr(
            fcntl,
            "flock",
            lambda _fd, _op: (_ for _ in ()).throw(OSError(errno.EBADF, "bad fd")),
        )
        with pytest.raises(OSError):
            cache_mod._try_lock_file_nonblocking(handle)


def test_win32_locking_retries_transient_and_aborts_on_permanent_errors(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import errno
    import importlib.util
    import types

    src_path = Path(__file__).resolve().parents[2] / "src" / "mesh" / "runner" / "cache.py"
    spec = importlib.util.spec_from_file_location("_mesh_cache_win32_sim", src_path)
    assert spec is not None and spec.loader is not None
    win_mod = importlib.util.module_from_spec(spec)

    calls = {"count": 0}
    fake_msvcrt = types.ModuleType("msvcrt")
    fake_msvcrt.LK_NBLCK = 2  # type: ignore[attr-defined]
    fake_msvcrt.LK_UNLCK = 0  # type: ignore[attr-defined]
    fake_msvcrt.locking = lambda _fd, _mode, _nbytes: None  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "_mesh_cache_win32_sim", win_mod)
    spec.loader.exec_module(win_mod)

    probe = tmp_path / "win.lock"
    probe.write_bytes(b"")

    def _win_oserror(err: int, msg: str, winerror: int | None) -> OSError:
        exc = OSError(err, msg)
        exc.winerror = winerror  # type: ignore[attr-defined]
        return exc

    with probe.open("r+b") as handle:
        # Transient lock violation (winerror=33) reports contention and retries cleanly.
        def _transient_then_ok(_fd: int, _mode: int, _nbytes: int) -> None:
            calls["count"] += 1
            if calls["count"] < 3:
                raise _win_oserror(errno.EACCES, "lock violation", 33)

        monkeypatch.setattr(fake_msvcrt, "locking", _transient_then_ok)
        win_mod._lock_file_blocking(handle, timeout_seconds=1.0)
        assert calls["count"] == 3

        monkeypatch.setattr(
            fake_msvcrt,
            "locking",
            lambda _fd, _mode, _nbytes: (_ for _ in ()).throw(
                _win_oserror(errno.EACCES, "sharing violation", 32)
            ),
        )
        assert win_mod._try_lock_file_nonblocking(handle) is False

        # Permanent ERROR_ACCESS_DENIED (winerror=5) aborts immediately with 0 retries.
        calls["count"] = 0

        def _perm_denied(_fd: int, _mode: int, _nbytes: int) -> None:
            calls["count"] += 1
            raise _win_oserror(errno.EACCES, "access denied", 5)

        monkeypatch.setattr(fake_msvcrt, "locking", _perm_denied)
        with pytest.raises(OSError):
            win_mod._lock_file_blocking(handle, timeout_seconds=1.0)
        assert calls["count"] == 1

        # Indefinite contention aborts with TimeoutError instead of looping forever.
        monkeypatch.setattr(
            fake_msvcrt,
            "locking",
            lambda _fd, _mode, _nbytes: (_ for _ in ()).throw(
                _win_oserror(errno.EACCES, "held forever", 33)
            ),
        )
        with pytest.raises(TimeoutError):
            win_mod._lock_file_blocking(handle, timeout_seconds=0.05)
