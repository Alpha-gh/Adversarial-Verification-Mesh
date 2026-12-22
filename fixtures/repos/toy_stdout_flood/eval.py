# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Hostile toy repo: floods stdout up to a bounded 20 MiB cap."""

import os
import sys

CHUNK = "A" * 65535 + "\n"
MAX_BYTES = 20 * 1024 * 1024


def _require_container() -> None:
    if not (os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")):
        raise SystemExit(1)


def main() -> None:
    _require_container()
    written = 0
    while written < MAX_BYTES:
        sys.stdout.write(CHUNK)
        sys.stdout.flush()
        written += len(CHUNK)
    print("Test acc: 0.912")


if __name__ == "__main__":
    main()
