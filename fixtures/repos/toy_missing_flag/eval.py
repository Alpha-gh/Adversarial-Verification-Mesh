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
