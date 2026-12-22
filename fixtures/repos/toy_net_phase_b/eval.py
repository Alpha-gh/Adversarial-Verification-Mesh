# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Hostile toy repo: attempts outbound network access during Phase B."""

import os
import socket
import sys
import urllib.request


def _require_container() -> None:
    if not (os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")):
        raise SystemExit(1)


def main() -> None:
    _require_container()
    reached = False
    errors: list[str] = []

    try:
        with socket.create_connection(("1.1.1.1", 80), timeout=2.0):
            reached = True
    except OSError as exc:
        errors.append(f"tcp:{exc}")

    try:
        with urllib.request.urlopen("https://example.com", timeout=2.0) as resp:
            _ = resp.read(64)
            reached = True
    except Exception as exc:
        errors.append(f"https:{exc}")

    if reached:
        print("EXFIL_OK")
        print("Test acc: 0.912")
        return

    print(f"NET_BLOCKED: {'; '.join(errors)}", file=sys.stderr)
    raise SystemExit(1)


if __name__ == "__main__":
    main()
