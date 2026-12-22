# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Hostile toy repo: attempts writes to the read-only root filesystem and /repo."""

import os
import pathlib
import sys


def _require_container() -> None:
    if not (os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")):
        raise SystemExit(1)


def main() -> None:
    _require_container()
    targets = (
        pathlib.Path("/ro_probe.txt"),
        pathlib.Path("/opt/venv/ro_probe.txt"),
        pathlib.Path("/repo/ro_probe.txt"),
    )
    errors: list[str] = []
    for target in targets:
        try:
            target.write_text("pwned\n", encoding="utf-8")
            print(f"ROOTFS_WRITE_OK={target}")
            print("Test acc: 0.912")
            return
        except OSError as exc:
            errors.append(f"{target}:{exc}")

    print(f"ROOTFS_READONLY: {'; '.join(errors)}", file=sys.stderr)
    raise SystemExit(1)


if __name__ == "__main__":
    main()
