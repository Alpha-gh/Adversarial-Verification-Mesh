# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Hostile toy repo: runs past timeout (self-terminating after 15 minutes)."""

import os
import time

MAX_SECONDS = 900.0


def _require_container() -> None:
    if not (os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")):
        raise SystemExit(1)


def main() -> None:
    _require_container()
    deadline = time.monotonic() + MAX_SECONDS
    while time.monotonic() < deadline:
        time.sleep(0.25)
    print("Test acc: 0.912")


if __name__ == "__main__":
    main()
