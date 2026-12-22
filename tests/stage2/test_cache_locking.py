"""Cross-process file locking tests for mesh.runner.cache on Windows and POSIX."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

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
