# Mesh Contributors

`mesh` is a three-member collaborative project whose stages communicate strictly through versioned JSON contracts documented in [`AGENTS.md`](AGENTS.md) and [`project_context.md`](project_context.md).

## Team Contribution Summary

| Member | Contributor | Primary Scope & Responsibilities |
| --- | --- | --- |
| Member A | Rishow Kunwar | Stage 1: Extraction and ingestion (`src/mesh/llm`, `src/mesh/ingest`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`). |
| Member B | [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) · [arnabbyte/mesh-b](https://github.com/arnabbyte/mesh-b) (private) | Primary contributor for Stage 2 — Sandbox Runner, Deterministic Judge, Dependency Cache, Security Tests and Verification (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`). |
| Member C | [Arghyadeep Ghosh (@Alpha-gh)](https://github.com/Alpha-gh) | Platform, Contracts, Reporting, Evaluation and Integration (`src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`, root configuration & CI). |

---

## Stage 2 Contributions — Member B

**Primary contributor for Stage 2** — [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) · [arnabbyte/mesh-b](https://github.com/arnabbyte/mesh-b) (private)

Arnab’s contributions include the Stage 2 Sandbox Runner, Deterministic Judge, immutable Dependency Cache, Security Tests, Benchmark Mutations, and Docker Verification tooling.

- **Detailed contribution record**: [docs/contributions/arnab-patra.md](docs/contributions/arnab-patra.md)
- **Verification evidence ledger**: [docs/verification/stage2-member-b.md](docs/verification/stage2-member-b.md)
- **Operational documentation**: [docs/stage2.md](docs/stage2.md)

### Chronological Stage 2 Commit History (`b/fix-docker`)

All 13 commits below on branch `b/fix-docker` are authored and committed solely by `arnabbyte`. Functional engineering commits are distinguished from documentation and attribution commits:

| Commit | Kind | Author | Summary & Affected Components |
| --- | --- | --- | --- |
| `a027ec3` | Functional | `arnabbyte` | Safe SHA-pinned shallow checkout (`checkout.py`), static manifest/AST environment detection (`envdetect.py`), and 3 base toy fixtures |
| `eccca2b` | Functional | `arnabbyte` | Two-phase Docker sandbox runner (`sandbox.py`), non-root Python 3.10–3.12 Dockerfiles, Squid egress allowlist proxy, and mocked SDK signature-validated tests |
| `a69a31d` | Functional | `arnabbyte` | Pure-function metric parsers (`parsers.py`), decimal unit normalizer (`units.py`), resolution-aware tolerance engine (`tolerance.py`), and Hypothesis property tests |
| `113a62f` | Functional | `arnabbyte` | Ruff and Mypy strict compatibility across Stage 2 runner, judge, and tests |
| `3f873c3` | Functional | `arnabbyte` | End-to-end `SandboxClaimRunner` (`claim_runner.py`), failure classifier (`classifier.py`), timed regex worker, verdict assembly, and JSONL event emission |
| `6129519` | Functional | `arnabbyte` | 8 hostile red-team repos + 2 failure fixtures (`fixtures/repos/`), static & Docker security tests (`tests/security/`), 8 mutation injectors (`benchmark/mutations/`), and `docs/stage2.md` |
| `656a21b` | Functional | `arnabbyte` | Hardened Docker SDK 7.2.0 stream handling, wait-timeout classification, strict `MESH_REQUIRE_DOCKER=1` diagnostics, and VM Docker test caps |
| `542a898` | Functional | `arnabbyte` | Pre-start container stream attachment, bounded stream draining, socket vs `ENTRYPOINT_NOT_FOUND` fix, and `argparse` `MISSING_FLAG` fix |
| `ef83cd5` | Functional | `arnabbyte` | Supervised rootless Docker verification automation (`docker/vm/mesh-vm.sh`), 103 offline self-tests (`test-dry-run.sh`), and documentation |
| `a80f7c3` | Docs / Attribution | `arnabbyte` | Initial `README.md`, `CONTRIBUTORS.md`, and source attribution headers across runner and judge modules |
| `92d9647` | Docs / Attribution | `arnabbyte` | Attribution headers for Dockerfiles and `__init__.py` package modules |
| `9b3b6a9` | Functional | `arnabbyte` | Content-addressed immutable `DependencyCache` (`cache.py`) with bounded streaming archival/restoration, LRU pruning, `CSV_CELL` boolean guards, and opt-in `toy_phase_a_proxy` live proxy test |
| `059fcd7` | Functional | `arnabbyte` | Resolved Squid 6.14 overlapping `dstdomain` ACL conflicts (`allowlist.txt`), disabled ICMP pinger (`pinger_enable off`), and updated exact allowlist equality test (`test_sandbox.py`) |

Reviewers inspecting a branch with this history can examine any commit directly via `git show <hash>`.

---

## Verification Scope Summary

- **Offline WSL validation**: 331 offline pytest cases passed (`14` `docker` and `1` `network` tests deselected by default), `240` Stage 2 and security offline tests passed, `103` automation dry-run checks passed, plus Ruff, Mypy (`47` source files), Import Linter (`1 kept, 0 broken`), and frozen contract schema validation.
- **Historical HP Victus native persistent Ubuntu 24.04.5 verification**: Built all 4 Docker images and passed the `14/14` offline-network Docker suite (`20261222-024428`) prior to commit `059fcd7`, followed by a separate passing live Phase A proxy & dependency cache integration run (`1 passed in 24.12s`, installing `typing-extensions==4.12.2`) after rebuilding the corrected Squid proxy image.
- **Remaining pending work**: Full live revalidation on `059fcd7`, 5-repository public pilot evaluation, live mutated pilot benchmark runs, Member A `CSV_CELL` coordination, and Member C `configure_job(...)` wiring in `mesh.orchestrator` / `mesh.eval.harness`. See [docs/verification/stage2-member-b.md](docs/verification/stage2-member-b.md) for the complete ledger and caveats.

[Runner](src/mesh/runner) · [Judge](src/mesh/judge) · [Docker & Proxy](docker) · [Stage 2 tests](tests/stage2) · [Security tests](tests/security) · [Mutation experiments](benchmark/mutations) · [Contribution record](docs/contributions/arnab-patra.md) · [Verification ledger](docs/verification/stage2-member-b.md)
