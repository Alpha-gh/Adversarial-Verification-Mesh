"""Cross-process non-blocking file lock protecting active API-managed job runs."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import IO

if sys.platform == "win32":
    import msvcrt

    def _try_lock_handle(handle: IO[bytes]) -> bool:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock_handle(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock_handle(handle: IO[bytes]) -> bool:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def _unlock_handle(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class JobRunLock:
    """Advisory OS file lock held for the lifetime of a single job execution.

    Never unlinks the lock file on release so concurrent processes always coordinate
    on the same inode/file. Automatically released by the OS if the owning process dies.
    """

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = lock_path
        self._handle: IO[bytes] | None = None

    def acquire(self) -> bool:
        """Attempt to acquire an exclusive lock without blocking."""
        if self._handle is not None:
            return True
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        # Ensure at least 1 byte exists for Windows msvcrt byte-range locking.
        handle = self.lock_path.open("a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            if not _try_lock_handle(handle):
                handle.close()
                return False
            self._handle = handle
            return True
        except OSError:
            handle.close()
            return False

    def release(self) -> None:
        """Release the lock if currently held."""
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            _unlock_handle(handle)
        except OSError:
            pass
        finally:
            handle.close()

    def __enter__(self) -> JobRunLock:
        if not self.acquire():
            msg = f"Job run lock is already held: {self.lock_path}"
            raise BlockingIOError(msg)
        return self

    def __exit__(self, *_args: object) -> None:
        self.release()
