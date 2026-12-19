"""Toy repo requiring a missing private dataset."""

import pathlib
import sys

PRIVATE_DATASET = pathlib.Path("data/private_dataset.csv")


def main() -> None:
    if not PRIVATE_DATASET.is_file():
        print(
            f"MESH_PRIVATE_DATA: private dataset is not available: {PRIVATE_DATASET}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    print("Test acc: 0.912")


if __name__ == "__main__":
    main()
