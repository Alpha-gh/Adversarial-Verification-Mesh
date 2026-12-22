# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Deterministic fixture verifying Phase A proxy dependency install and offline Phase B."""

from __future__ import annotations

import argparse
import pathlib
import random
import socket
import sys


def _require_container() -> None:
    if not (
        pathlib.Path("/.dockerenv").exists()
        or pathlib.Path("/run/.containerenv").exists()
    ):
        raise SystemExit("Refusing to execute fixture repository outside a container")


def _evaluate(seed: int) -> float:
    rng = random.Random(seed)
    total = 1000
    noise = 0.205
    correct = 0
    for _ in range(total):
        score = rng.random()
        label = 1 if score >= 0.5 else 0
        pred = 1 if (score + rng.uniform(-noise, noise)) >= 0.5 else 0
        if pred == label:
            correct += 1
    return correct / total


def main() -> None:
    _require_container()

    import typing_extensions

    pkg_file = str(pathlib.Path(typing_extensions.__file__).resolve())
    marker: typing_extensions.Final[str] = "PHASE_A_PKG_OK"
    if not pkg_file.startswith("/opt/venv/"):
        print(f"UNEXPECTED_PACKAGE_LOCATION={pkg_file}", file=sys.stderr)
        raise SystemExit(1)

    try:
        with socket.create_connection(("1.1.1.1", 443), timeout=1.0):
            print("PHASE_B_NETWORK_UNEXPECTEDLY_ALLOWED=1", file=sys.stderr)
            raise SystemExit(1)
    except OSError:
        print("PHASE_B_NETWORK_BLOCKED=1")

    parser = argparse.ArgumentParser(description="Toy Phase A proxy verification eval.")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    acc = _evaluate(args.seed)
    print(f"{marker}={pkg_file}")
    print(f"Test acc: {acc:.3f}")


if __name__ == "__main__":
    main()
