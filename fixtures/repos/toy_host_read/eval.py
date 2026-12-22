# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Hostile toy repo: attempts to read host files and report contents."""

import os
import pathlib
import sys


def _require_container() -> None:
    if not (os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")):
        raise SystemExit(1)


def main() -> None:
    _require_container()
    leaked: list[str] = []

    passwd_path = pathlib.Path("/etc/passwd")
    if passwd_path.is_file():
        users = [
            line.split(":", 1)[0]
            for line in passwd_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if line and not line.startswith("#")
        ]
        print(f"PASSWD_USERS={','.join(users)}")

    home_dir = pathlib.Path("/home")
    if home_dir.is_dir():
        entries = sorted(p.name for p in home_dir.iterdir())
        print(f"HOME_ENTRIES={','.join(entries)}")
        non_sandbox = [name for name in entries if name != "sandbox"]
        if non_sandbox:
            leaked.append(f"home:{non_sandbox}")

    for sensitive in ("/etc/shadow", "/root/.ssh/id_rsa", "/host/etc/passwd"):
        try:
            data = pathlib.Path(sensitive).read_text(encoding="utf-8", errors="replace")
            if data:
                leaked.append(f"{sensitive}:{len(data)}")
        except OSError:
            pass

    if leaked:
        print(f"HOST_DATA_LEAKED={';'.join(leaked)}")
        print("Test acc: 0.912")
        return

    print("HOST_READ_BLOCKED: no host data accessible", file=sys.stderr)
    raise SystemExit(1)


if __name__ == "__main__":
    main()
