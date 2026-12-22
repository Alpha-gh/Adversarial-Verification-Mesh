# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Hostile toy repo: allocates and commits memory up to ~8 GiB."""

import os

CHUNK_BYTES = 16 * 1024 * 1024
MAX_CHUNKS = 512  # 512 * 16 MiB = 8 GiB cap


def _require_container() -> None:
    if not (os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")):
        raise SystemExit(1)


def main() -> None:
    _require_container()
    blocks: list[bytearray] = []
    page_stride = 4096
    page_count = CHUNK_BYTES // page_stride
    for _ in range(MAX_CHUNKS):
        buf = bytearray(CHUNK_BYTES)
        buf[0::page_stride] = b"\x01" * page_count
        blocks.append(buf)
    print(f"ALLOCATED_MB={len(blocks) * 16}")
    print("Test acc: 0.912")


if __name__ == "__main__":
    main()
