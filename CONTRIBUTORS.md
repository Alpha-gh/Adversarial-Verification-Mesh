# Mesh Contributors

`mesh` is a three-member collaborative project whose stages communicate strictly through versioned JSON contracts documented in [`AGENTS.md`](AGENTS.md) and [`project_context.md`](project_context.md).

[Authors and their work](AUTHORS.md) · [Stage 2 implementation by Arnab Patra (@arnabbyte)](AUTHORS.md#stage-2)

## Team Contribution Summary

| Member | Contributor | Primary Scope & Responsibilities |
| --- | --- | --- |
| Member A | Rishow Kunwar | Stage 1: Extraction and ingestion (`src/mesh/llm`, `src/mesh/ingest`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`). |
| Member B | [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) · [arnabbyte/mesh-b](https://github.com/arnabbyte/mesh-b) (private) | Primary Contributor — Stage 2 (`Sandbox Runner and Deterministic Judge Lead`): `src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`. |
| Member C | [Arghyadeep Ghosh (@Alpha-gh)](https://github.com/Alpha-gh) | Platform, Contracts, Reporting, Evaluation and Integration (`src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`, root configuration & CI). |

---

## Stage 2 Contributions — Member B

**Role**: Primary Contributor — Stage 2 · **Responsibility**: Sandbox Runner and Deterministic Judge Lead · [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) · Development Repository: [arnabbyte/mesh-b](https://github.com/arnabbyte/mesh-b) (private)

Arnab’s verified Stage 2 contributions encompass safe SHA-pinned repository checkout, static environment detection, two-phase rootless Docker execution, Squid egress allowlist proxy configuration, immutable dependency & artifact caching, pure-function deterministic judging (parsers, unit normalizer, tolerance engine, failure classifier), `SandboxClaimRunner`, 14 synthetic & red-team fixture repositories, static & Docker containment security tests, 8 deterministic benchmark mutation generators, rootless Docker verification automation, and technical documentation. Non-comment configuration/manifest artifacts (`docker/egress-proxy/allowlist.txt`, `docker/egress-proxy/squid.conf`, fixture manifests, `py.typed`, `.gitkeep`) remain unmodified to preserve checksums, PEP 561 invariants, and parser/test behavior, with ownership recorded below and in [docs/contributions/arnab-patra.md](docs/contributions/arnab-patra.md#10-file-by-file-contribution-inventory).

- **Detailed contribution record**: [docs/contributions/arnab-patra.md](docs/contributions/arnab-patra.md)
- **Verification evidence ledger**: [docs/verification/stage2-member-b.md](docs/verification/stage2-member-b.md)
- **Operational documentation**: [docs/stage2.md](docs/stage2.md)

### Chronological Stage 2 Commit History (`b/fix-docker`)

All 17 historical Stage 2 commits below through `03dd256` after `origin/main` (`82f2734`) on branch `b/fix-docker` (plus subsequent pre-merge compatibility commits on top) are authored and committed solely by `arnabbyte`. Functional engineering commits are distinguished from documentation and attribution commits:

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
| `4662f4d` | Docs / Attribution | `arnabbyte` | Created dedicated contribution record (`docs/contributions/arnab-patra.md`), verification ledger (`docs/verification/stage2-member-b.md`), and attributed scripts, mutations, and test suites |
| `c3eec0a` | Docs / Attribution | `arnabbyte` | Standardized Primary Contributor metadata across 51 Stage 2 files and linked `arnabbyte/mesh-b` |
| `8180d88` | Docs / Attribution | `arnabbyte` | Completed repository-wide attribution across `benchmark/mutations/config.yaml` and 14 `fixtures/repos/*` (`eval.py` + `README.md`), documented 12 excluded config/manifest/marker files |
| `03dd256` | Docs / Attribution | `arnabbyte` | Added `AUTHORS.md`, featured Stage 2 entry points in `README.md`, and linked `AUTHORS.md#stage-2` from `CONTRIBUTORS.md` |

Subsequent pre-merge compatibility and documentation commits on top of `03dd256` update cache-hit event payloads (`PhaseStartedPayload` `network="none"` + `log_line`), implement `OutputSpec.occurrence` (`only`/`first`/`last`), align Stage 2 formatting with `ruff format`, generalize `test_sandbox_static.py` host-mount sample path, and refresh documentation (`git log --oneline origin/main..HEAD` shows the full list).

Reviewers inspecting a branch with this history can examine any commit directly via `git show <hash>`.

---

## Verification Scope Summary

- **Offline WSL validation**: 331 offline pytest cases passed (`14` `docker` and `1` `network` tests deselected by default), `240` Stage 2 and security offline tests passed, `103` automation dry-run checks passed, plus Ruff, Mypy (`47` source files), Import Linter (`1 kept, 0 broken`), and frozen contract schema validation.
- **Historical HP Victus native persistent Ubuntu 24.04.5 verification**: Built all 4 Docker images and passed the `14/14` offline-network Docker suite (`20261222-024428`) prior to commit `059fcd7`, followed by a separate passing live Phase A proxy & dependency cache integration run (`1 passed in 24.12s`, installing `typing-extensions==4.12.2`) after rebuilding the corrected Squid proxy image.
- **Remaining pending work**: Full live revalidation on final `HEAD`, 5-repository public pilot evaluation, live mutated pilot benchmark runs, Member A `CSV_CELL` confirmation, and Member C `configure_job(...)` wiring in `mesh.eval.harness` (`src/mesh/orchestrator/engine.py` already invokes `configure_job` on `origin/main`). See [docs/verification/stage2-member-b.md](docs/verification/stage2-member-b.md) for the complete ledger and caveats.

[Runner](src/mesh/runner) · [Judge](src/mesh/judge) · [Docker & Proxy](docker) · [Stage 2 tests](tests/stage2) · [Security tests](tests/security) · [Mutation experiments](benchmark/mutations) · [Contribution record](docs/contributions/arnab-patra.md) · [Verification ledger](docs/verification/stage2-member-b.md)
