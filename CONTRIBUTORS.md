# Mesh contributors

| Contributor | Project responsibility |
| --- | --- |
| Rishow Kunwar | Stage 1 · Paper ingestion and claim extraction |
| [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) | Stage 2 · Sandbox runner, judge and verification tests |
| [Arghyadeep Ghosh (@Alpha-gh)](https://github.com/Alpha-gh) | Stage 3 · Platform, reporting, evaluation and integration |

The [project ownership table](AGENTS.md) describes the scope of each role. The Git history records individual changes.

## Stage 2 contributions

**Arnab Patra · [@arnabbyte](https://github.com/arnabbyte) · Member B**

[Personal development repository](https://github.com/arnabbyte/mesh-b) (private) · [Team project](https://github.com/Alpha-gh/Adversarial-Verification-Mesh)

The nine commits below document the original Stage 2 implementation. Links lead to the private development repository. Reviewers with a team checkout containing this history can also run `git show 542a898` or substitute any short commit ID from the table.

| Commit | Change |
| --- | --- |
| [`a027ec3`](https://github.com/arnabbyte/mesh-b/commit/a027ec306cc8e9ece204338aa2a53f6312e11495) | Pinned checkout, environment detection and toy fixtures |
| [`eccca2b`](https://github.com/arnabbyte/mesh-b/commit/eccca2b6dbce885eb44ed2b99364b16fd2898ecb) | Two-phase Docker sandbox |
| [`a69a31d`](https://github.com/arnabbyte/mesh-b/commit/a69a31d8545889c2017fb49b88df2af7957b5b18) | Metric parsers, unit conversion, tolerances and property tests |
| [`113a62f`](https://github.com/arnabbyte/mesh-b/commit/113a62f51ce49c9d6270c5e580ae584c173c93e8) | Ruff and mypy compatibility |
| [`3f873c3`](https://github.com/arnabbyte/mesh-b/commit/3f873c368b379576964a740a73cc9d0dc8170bfe) | Claim execution, verdict assembly and run events |
| [`6129519`](https://github.com/arnabbyte/mesh-b/commit/612951907702d19db73a6cd7a810d38e460f36f2) | Security fixtures, mutation injectors and Stage 2 documentation |
| [`656a21b`](https://github.com/arnabbyte/mesh-b/commit/656a21ba5318778d84219e536cd45816511c49af) | Docker stream handling, timeouts and integration tests |
| [`542a898`](https://github.com/arnabbyte/mesh-b/commit/542a8989c739c39d4b229bd6f15bb23f55d6cfb8) | Pre-start attachment and failure classification fixes |
| [`ef83cd5`](https://github.com/arnabbyte/mesh-b/commit/ef83cd5a0d9b2c9b9d8289ca47f0c72d5584eb77) | Verification automation and documentation |

## Verification scope

The development runs recorded 318 passing offline tests in WSL and 103 passing automation checks. A separate native Ubuntu run (`20261221-223110`) passed all 14 Docker cases before final formatting and test additions. These fixtures did not exercise live dependency installation through the Phase A proxy.

[Runner](src/mesh/runner) · [Judge](src/mesh/judge) · [Stage 2 tests](tests/stage2) · [Security tests](tests/security) · [Mutation experiments](benchmark/mutations) · [Stage 2 guide](docs/stage2.md)
