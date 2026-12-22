# Stage 2 · Sandbox & security fixture · Member B
# Primary Contributor (Stage 2): Arnab Patra (@arnabbyte)
# GitHub: https://github.com/arnabbyte
# Development Repository: https://github.com/arnabbyte/mesh-b

"""Deterministic toy evaluation script."""

import argparse
import random


def evaluate(seed: int) -> float:
    """Compute a deterministic synthetic test accuracy for the given seed."""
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
    parser = argparse.ArgumentParser(description="Run toy deterministic eval.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    args = parser.parse_args()
    acc = evaluate(args.seed)
    print(f"Test acc: {acc:.3f}")


if __name__ == "__main__":
    main()
