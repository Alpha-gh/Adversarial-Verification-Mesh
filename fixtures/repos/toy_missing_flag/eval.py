# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Toy repo with renamed CLI flag (--new-flag instead of --old-flag)."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="Toy eval with renamed CLI flag.")
    parser.add_argument("--new-flag", type=int, required=True, help="Updated flag.")
    args = parser.parse_args()
    _ = args.new_flag
    print("Top-1: 80.0")


if __name__ == "__main__":
    main()
