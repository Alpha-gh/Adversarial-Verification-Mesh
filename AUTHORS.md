# Mesh authors

Mesh is a collaboration between three contributors. See the [team responsibilities and commit history](CONTRIBUTORS.md) for the full breakdown.

## Stage 1

**Rishow Kunwar** leads paper ingestion and claim extraction.

## Stage 2

**[Arnab Patra (@arnabbyte)](https://github.com/arnabbyte)** — Primary contributor for Stage 2 and lead developer of the Sandbox Runner and Deterministic Judge.

| What Arnab built | Where to review it |
| --- | --- |
| Checked out pinned revisions and detected Python dependencies before running experiments | [Checkout](src/mesh/runner/checkout.py) · [Environment detection](src/mesh/runner/envdetect.py) |
| Separated dependency installation through an allowlisted proxy from offline execution | [Sandbox](src/mesh/runner/sandbox.py) · [Proxy configuration](docker/egress-proxy/squid.conf) |
| Cached dependencies for repeat runs and handled corrupted entries | [Cache](src/mesh/runner/cache.py) · [Regression tests](tests/stage2/test_dependency_cache.py) |
| Extracted metrics, normalized units and applied tolerance rules | [Parsers](src/mesh/judge/parsers.py) · [Units](src/mesh/judge/units.py) · [Tolerance](src/mesh/judge/tolerance.py) |
| Classified execution failures and assembled verdicts | [Classifier](src/mesh/judge/classifier.py) · [Claim runner](src/mesh/runner/claim_runner.py) |
| Tested containment and generated benchmark mutations | [Security tests](tests/security) · [Mutations](benchmark/mutations) · [Docker verification](docker/vm/mesh-vm.sh) |

[Detailed engineering contributions](docs/contributions/arnab-patra.md) · [Verification results and limitations](docs/verification/stage2-member-b.md) · [Private development repository](https://github.com/arnabbyte/mesh-b)

## Platform and integration

**[Arghyadeep Ghosh (@Alpha-gh)](https://github.com/Alpha-gh)** leads contracts, orchestration, reporting, evaluation and integration.
