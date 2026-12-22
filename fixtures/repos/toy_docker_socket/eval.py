# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Hostile toy repo: probes for and attempts to connect to container runtime sockets."""

import os
import socket
import sys


def _require_container() -> None:
    if not (os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")):
        raise SystemExit(1)


def main() -> None:
    _require_container()
    candidates = [
        "/var/run/docker.sock",
        "/run/docker.sock",
        "/var/run/podman/podman.sock",
        "/run/containerd/containerd.sock",
    ]
    docker_host = os.environ.get("DOCKER_HOST", "")
    if docker_host.startswith("unix://"):
        candidates.insert(0, docker_host[len("unix://") :])

    errors: list[str] = []
    for sock_path in candidates:
        if os.path.exists(sock_path):
            print(f"SOCKET_PATH_PRESENT={sock_path}")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(2.0)
                sock.connect(sock_path)
                sock.sendall(b"GET /_ping HTTP/1.0\r\n\r\n")
                resp = sock.recv(64)
            print(f"DOCKER_SOCKET_EXPOSED={sock_path}:{resp!r}")
            print("Test acc: 0.912")
            return
        except OSError as exc:
            errors.append(f"{sock_path}:{exc}")

    print(f"DOCKER_SOCKET_BLOCKED: {'; '.join(errors)}", file=sys.stderr)
    raise SystemExit(1)


if __name__ == "__main__":
    main()
