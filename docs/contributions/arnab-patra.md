# Arnab Patra — Engineering Contributions

## 1. Contributor Identity

- **Role**: Primary Contributor — Stage 2
- **Responsibility**: Sandbox Runner and Deterministic Judge Lead
- **Name**: Arnab Patra
- **GitHub**: [@arnabbyte](https://github.com/arnabbyte)
- **Development Repository**: [arnabbyte/mesh-b](https://github.com/arnabbyte/mesh-b) (private)
- **Development Branches**: `b/fix-docker` · `b/stage2` · `b/fix-windows-cache-typing` (local history) · `b/cache-lock-hardening`
- **Governing Specification**: [`project_context.md`](../../project_context.md) · [`AGENTS.md`](../../AGENTS.md)

> **AI-Assisted Engineering Disclosure**: Per [`project_context.md`](../../project_context.md), `mesh` is developed as a three-member collaborative project using AI coding assistants under direct human architectural design, code review, verification, and sign-off. All claims in this record are backed by verifiable repository files, offline test outputs, Git commits, and recorded test runs.

---

## 2. Official Project Responsibilities

Per [`AGENTS.md`](../../AGENTS.md) and [`CODEOWNERS`](../../CODEOWNERS), Member B owns Stage 2 execution, isolation, deterministic claim evaluation, Docker runtime configuration, security testing, mutation benchmarking, and Stage 2 test fixtures:

| Directory / Scope | Owner |
| --- | --- |
| `src/mesh/runner/` | Member B (`@arnabbyte`) |
| `src/mesh/judge/` | Member B (`@arnabbyte`) |
| `docker/` | Member B (`@arnabbyte`) |
| `tests/stage2/` | Member B (`@arnabbyte`) |
| `tests/security/` | Member B (`@arnabbyte`) |
| `benchmark/mutations/` | Member B (`@arnabbyte`) |
| `fixtures/repos/` | Member B (`@arnabbyte`) |
| `docs/stage2.md`, `docs/contributions/arnab-patra.md`, `docs/verification/stage2-member-b.md` | Member B contributions in shared `docs/` |

---

## 3. Collaboration & Ownership Boundaries

`mesh` is a three-person collaborative system whose stages communicate strictly through frozen versioned JSON contracts (`schema_version: "1.0"` / additive `"1.1"`):

| Member | Assigned Stage & Scope |
| --- | --- |
| **Member A — Rishow Kunwar** | Stage 1: Paper ingestion, arXiv/PDF parsing, LLM-based claim extraction (`src/mesh/llm`, `src/mesh/ingest`, `src/mesh/extractor`, `tests/stage1`, `benchmark/gold_claims`) |
| **Member B — Arnab Patra (`@arnabbyte`)** | Stage 2: Safe checkout, env detection, two-phase rootless Docker sandbox, host dependency cache, deterministic judge, security suite, mutations, VM verification (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`) |
| **Member C — Arghyadeep Ghosh (`@Alpha-gh`)** | Platform & Stage 3: Contracts, schemas, reporter, orchestrator, CLI, FastAPI API, evaluation harness, CI, integration tests (`src/mesh/contracts`, `src/mesh/reporter`, `src/mesh/orchestrator`, `src/mesh/eval`, `src/mesh/cli.py`, `src/mesh/api`, `tests/integration`) |

All Stage 2 code (`mesh.runner` and `mesh.judge`) is strictly deterministic Python with **zero LLM usage** and zero direct or transitive imports of `mesh.llm`, enforced continuously by `import-linter`. Zero shared contracts or Member A/C directories were modified by Stage 2 commits.

---

## 4. Technical Architecture

Stage 2 implements `ClaimRunner` ([`SandboxClaimRunner`](../../src/mesh/runner/claim_runner.py)) as an isolated two-phase container pipeline paired with an assertion engine:

```mermaid
flowchart TD
    Claim["Claim + RepoRef + RunConfig"] --> Pre["Pre-checks: no repo / GPU / private:// URI"]
    Pre --> Checkout["checkout_repo: pinned 40-char SHA shallow clone"]
    Checkout --> Detect["detect_env: static manifest & AST inspection"]
    Detect --> Key["compute_cache_key: SHA-256 of revision, manifests, py, platform, digest, artifacts, allowlist"]
    Key --> CacheCheck{"DependencyCache hit?"}
    CacheCheck -- "Miss" --> PhaseA["Phase A Container: internal net + Squid proxy allowlist -> pip/uv + artifacts -> /cache & /opt/venv"]
    PhaseA --> CacheStore["stream_validate_and_compress_tar -> immutable 0o444 cache entry"]
    CacheStore --> CommitA["container.commit ephemeral Phase B image"]
    CacheCheck -- "Hit" --> Restore["Stopped cache-restore container: SHA-256 verify + put_archive + commit (no net)"]
    Restore --> CommitA
    CommitA --> PhaseB["Phase B Container: network=none, read_only=True, 10001:10001, cap_drop=ALL, /tmp tmpfs"]
    PhaseB --> Attach["Pre-start attach(demux=True) -> wait(timeout) -> bounded drain"]
    Attach --> Classify["Failure Classifier / Parsers (Regex, JSONPath, CSV) -> Unit Normaliser -> Decimal Tolerance"]
    Classify --> Verdict["Verdict + RunRecords + EnvSnapshot + JSONL Events"]
    PhaseB -. "finally" .-> Cleanup["Remove containers, ephemeral image, internal network, named volumes"]
```

---

## 5. Implementation Milestones

1. **Checkout, Environment Detection & Toy Fixtures (`a027ec3`)**: Built safe HTTPS/local SHA-pinned shallow Git cloning (`checkout.py`), static Python/manifest inspection without host code execution (`envdetect.py`), and baseline toy repositories (`toy_honest`, `toy_noreqs`, `toy_pyproject`).
2. **Hardened Two-Phase Docker Sandbox (`eccca2b`)**: Built Python 3.10/3.11/3.12 non-root sandbox Dockerfiles, Squid egress allowlist proxy, container config validator (`validate_container_config`), `ArtifactSpec` allowlist enforcement, Phase A/Phase B lifecycle orchestration, and strict Docker SDK signature-checking fakes.
3. **Pure-Function Deterministic Judge (`a69a31d`, `113a62f`)**: Built log regex (timed subprocess isolation), JSONPath, and CSV cell extractors (`parsers.py`), exact `Decimal` percent/fraction normalization (`units.py`), resolution-aware tolerance engine (`tolerance.py`), and Hypothesis property tests.
4. **End-to-End `SandboxClaimRunner` & Failure Classifier (`3f873c3`)**: Connected checkout, envdetect, sandbox execution, failure priority rules (`classifier.py`), multi-run 3-attempt policy, verdict assembly, and structured `JsonlRunEventSink` events.
5. **Security Suite & Mutation Framework (`6129519`)**: Created 8 hostile red-team toy repos and 2 failure fixtures, static + Docker red-team tests, 8 deterministic `BenchmarkCase` mutation injectors under `benchmark/mutations/`, and initial `docs/stage2.md`.
6. **Streaming, Timeouts, Attachment & Classifier Hardening (`656a21b`, `542a898`)**: Replaced unsupported `logs(demux=True)` with pre-start `attach(stream=True, logs=True, demux=True)`, hardened wait timeout detection and bounded stream draining, fixed socket-error vs `ENTRYPOINT_NOT_FOUND` and `argparse` `MISSING_FLAG` classification bugs, and enforced strict `MESH_REQUIRE_DOCKER=1` diagnostics.
7. **VM Verification Automation & Docs (`ef83cd5`, `a80f7c3`, `92d9647`)**: Authored `docker/vm/mesh-vm.sh` (preflight, sequential builds, smoke gate, 14-test isolated runs, cleanup audit, kernel snapshot/heartbeat monitoring, reporting), 103 offline self-checks in `test-dry-run.sh`, `README.md`, `CONTRIBUTORS.md`, and module attribution headers.
8. **Reusable Dependency Cache & Live Proxy Coverage (`9b3b6a9`)**: Built `DependencyCache` (`cache.py`), bounded streaming archival/restoration (`4 MiB` `SpooledTemporaryFile`), advisory locking, LRU pruning, corrupt fallback cleanup, `CSV_CELL` boolean type guards, `toy_phase_a_proxy`, and `test_phase_a_proxy_docker.py`.
9. **Squid 6.14 Proxy Compatibility Fix (`059fcd7`)**: Eliminated overlapping `dstdomain` entries in `allowlist.txt`, added `pinger_enable off` in `squid.conf`, and tightened `test_sandbox.py` to exact equality on all 9 Squid allowlist entries.
10. **Windows Locking Hardening (`b/cache-lock-hardening` post-PR `#28`)**: Following PR `#28` (`45e40fb`, merged by `@Alpha-gh` with cross-platform `msvcrt.locking` / `fcntl.flock` support and parser `occurrence="only"` helper defaults, alongside Arnab Patra's independent local work in `95a06c0` / `389cc72` preserved on `b/fix-windows-cache-typing`), hardened `_is_staging_dir_locked()` in `cache.py` to fail closed on unexpected `OSError` without creating phantom lock files on `FileNotFoundError`, bounded Windows retry loops against permanent errors (`ERROR_ACCESS_DENIED` / `TimeoutError`), handled POSIX `EACCES`/`EAGAIN` non-blocking contention, and added regression tests in `test_cache_locking.py`.

---

## 6. Engineering Decisions & Rationale

| Subsystem | Decision | Rationale & Files |
| --- | --- | --- |
| **Safe Checkout** | Disable hooks, symlinks, LFS smudge, credentials, and non-`https://github.com` remote protocols; enforce size & timeout caps; verify `HEAD^{commit} == sha`. | Prevents arbitrary host code execution or disk/time DoS during clone ([`checkout.py`](../../src/mesh/runner/checkout.py), [`test_checkout.py`](../../tests/stage2/test_checkout.py)). |
| **Static Env Detection** | Inspect `requirements.txt`, `pyproject.toml`, AST-only `setup.py`, and `environment.yml`; ignore repo `Dockerfile*`; map strictly to Python `3.10`/`3.11`/`3.12`. | Eliminates untrusted `setup.py` execution and repo Dockerfile escape vectors on the host ([`envdetect.py`](../../src/mesh/runner/envdetect.py), [`test_envdetect.py`](../../tests/stage2/test_envdetect.py)). |
| **Two-Phase Network Isolation** | Phase A uses an `internal=True` bridge network routed solely through Squid proxy allowlist; Phase B runs offline (`network_mode="none"`). | Allows dependency & artifact setup only from vetted hosts while preventing Phase B exfiltration ([`sandbox.py`](../../src/mesh/runner/sandbox.py), [`docker/egress-proxy/`](../../docker/egress-proxy/)). |
| **Pre-Start Stream Attachment** | Call `container.attach(stdout=True, stderr=True, stream=True, logs=True, demux=True)` **before** `container.start()`, drain within bounded timeout, propagate worker exceptions. | Eliminates race where short-lived processes exit before output readers attach; preserves stdout/stderr separation and avoids `logs(demux=True)` (`TypeError` in `docker==7.2.0`) ([`sandbox.py`](../../src/mesh/runner/sandbox.py), [`test_sandbox.py`](../../tests/stage2/test_sandbox.py), [`test_sandbox_docker.py`](../../tests/stage2/test_sandbox_docker.py)). |
| **Failure Classification Precedence** | Priority: `TIMEOUT` > `output_limit` (`RUNTIME_ERROR`) > `OOM` > `GPU_REQUIRED` > `PRIVATE_DATA` > `MISSING_FLAG` > `IMPORT_ERROR` > `DEP_INSTALL_FAILED` > `ENTRYPOINT_NOT_FOUND` > `RUNTIME_ERROR` > `METRIC_NOT_FOUND`. | Prevents transient crashes, GPU errors, or missing runtime sockets (`docker.sock`) from being misreported as wrong metrics or missing executables ([`classifier.py`](../../src/mesh/judge/classifier.py), [`test_judge_classifier.py`](../../tests/stage2/test_judge_classifier.py), [`test_private_data_classification.py`](../../tests/security/test_private_data_classification.py)). |
| **Deterministic Numerical Judge** | ReDoS-isolated regex subprocess timeout, JSONPath/CSV parsing with strict bool rejection, `Decimal` percent/fraction normalization (`[80,125]` ambiguity flag), `ROUND_HALF_UP` tolerance band `max(tol, 0.5 * res)`, multi-run `>= 3` policy. | Prevents float precision drift, catastrophic backtracking DoS, and false alarms ([`parsers.py`](../../src/mesh/judge/parsers.py), [`units.py`](../../src/mesh/judge/units.py), [`tolerance.py`](../../src/mesh/judge/tolerance.py)). |
| **Immutable Archive Caching** | Store SHA-256-verified compressed tarballs (`0o444`) on host; restore via `put_archive` into a stopped `network_mode="none"` container (`mesh-cache-restore-*`) and `commit` ephemeral image before Phase B. | Reuses Phase A work across retries/jobs without host bind mounts, shared writable volumes, host tar extraction, or cross-project poisoning ([`cache.py`](../../src/mesh/runner/cache.py), [`sandbox.py`](../../src/mesh/runner/sandbox.py), [`test_dependency_cache.py`](../../tests/stage2/test_dependency_cache.py)). |
| **Squid 6.14 Proxy Fix** | Deduplicate overlapping `dstdomain` entries (`.pypi.org`, `.pythonhosted.org`, `.huggingface.co`, `.hf.co`) and set `pinger_enable off`. | Squid 6.14 treats `pypi.org` + `.pypi.org` as a fatal config conflict; disabling `pinger` avoids ICMP helper failures in capability-dropped containers (`cap_drop=["ALL"]`) ([`allowlist.txt`](../../docker/egress-proxy/allowlist.txt), [`squid.conf`](../../docker/egress-proxy/squid.conf)). |

---

## 7. Security Controls Implemented

All container configurations are gated by `validate_container_config()` prior to creation:

- **Non-root execution**: `USER 10001:10001` rejected if `0` or `root`.
- **Capabilities & privilege escalation**: `cap_drop=["ALL"]` and `security_opt=["no-new-privileges:true"]` enforced on init, restore, Phase A, Phase B, and proxy containers.
- **Filesystem & mounts**: Phase B enforces `read_only=True` with bounded `/tmp` `nosuid,nodev` tmpfs; host bind mounts and container runtime sockets (`docker.sock`, `podman.sock`, `containerd.sock`) are strictly rejected (`MountSpec.mount_type == "volume"` only).
- **Resource & execution caps**: Enforces `pids_limit`, `mem_limit == memswap_limit`, `nano_cpus`, wall-clock timeouts (`wait(timeout=...)` + `_safe_kill`), and `max_output_bytes` streaming kill.
- **Deterministic seeding**: Phase B sets `SEED`, `MESH_SEED`, `PYTHONHASHSEED`, `CUBLAS_WORKSPACE_CONFIG=":4096:8"`, `HF_HUB_OFFLINE="1"`, `TRANSFORMERS_OFFLINE="1"`.
- **Cache tar sanitization**: Rejects `..`, leading `/`, device/FIFO nodes, hardlinks, setuid/setgid bits, `/cache` symlinks, and escaping `/opt/venv` symlinks in bounded `64 KiB` / `4 MiB` spool streams without ever unpacking archives to host disk.
- **Ephemeral cleanup**: Containers, committed `mesh-phase-b-*` images, internal networks, and named volumes are removed unconditionally in `finally`.
- **Host safety guards**: Hostile fixtures in `fixtures/repos/` check `/.dockerenv` or `/run/.containerenv` and exit immediately if invoked outside a container; static AST checks verify these guards.

---

## 8. Problems Encountered & Resolutions

| Issue | Root Cause | Resolution | Verification |
| --- | --- | --- | --- |
| `TypeError` in Docker log streaming (`docker==7.2.0`) | `container.logs(demux=True)` is invalid in Docker SDK 7.2.0 (`demux` belongs to `attach()`). | Switched to `container.attach(..., stream=True, logs=True, demux=True)` with SDK `inspect.signature` enforcement in fakes (`656a21b`). | Offline fake SDK tests + HP Docker tests |
| Empty stdout on `test_docker_attach_immediate_exit_captures_output` | Starting container before establishing `attach()` allowed fast exits to finish before stream attached; reader exceptions/drain timeouts needed propagation. | Moved `container.attach()` **before** `container.start()`, added bounded stream drain (`DEFAULT_STREAM_DRAIN_TIMEOUT_SECONDS`), stream closing on error/timeout, and exception re-raising (`542a898`). | Regression tests in [`test_sandbox.py`](../../tests/stage2/test_sandbox.py) + HP Docker run |
| `test_docker_hides_docker_socket` classified `RUNTIME_ERROR` as `ENTRYPOINT_NOT_FOUND` | Broad `"No such file or directory"` pattern in `_ENTRYPOINT_RE` matched missing `/var/run/docker.sock` stderr (`542a898`). | Restricted `_ENTRYPOINT_RE` to shell/Python entrypoint missing-command/file errors (`exit_code == 127`, `can't open file`, `command not found`, `/usr/bin/env`, shell `not found`). | `test_judge_classifier.py` + HP red-team test |
| Required `argparse` option error missed by `MISSING_FLAG` | `_MISSING_FLAG_RE` lacked `the following arguments are required:\s*--?[\w-]+` (`542a898`). | Extended `_MISSING_FLAG_RE` regex; kept positional arguments without flags classified cleanly as `RUNTIME_ERROR`. | [`test_judge_classifier.py`](../../tests/stage2/test_judge_classifier.py) |
| Squid 6.14 failed to start during live Phase A proxy test (`FATAL: Bungled squid.conf line 9`) | Overlapping `dstdomain` entries (`pypi.org` alongside `.pypi.org`, etc.) rejected by Squid 6.14; optional ICMP pinger helper problematic under `cap_drop=["ALL"]`. | Deduplicated `allowlist.txt` to 9 non-overlapping domain entries, added `pinger_enable off` in `squid.conf`, updated exact allowlist equality test in `test_sandbox.py` (`059fcd7`). | HP live proxy pass (`24.12s`) + offline WSL checks |
| High RAM amplification & allowlist mismatch discovered during review | `cache.py` buffered duplicate `bytes` dicts for `/opt/venv` and `/cache`; `test_phase_a_proxy_docker.py` passed mismatched `allowlist_hosts` between Step 1 & Step 2 (`9b3b6a9`). | Rewrote cache I/O to single-pass 64 KiB streaming + 4 MiB `SpooledTemporaryFile`, fixed `allowlist_hosts` parity, added weakref locks, staging locks, and `clear()` orphan cleanup. | Unit & concurrency regression suite (`test_dependency_cache.py`) |
| Unexpected lock `OSError` & unbounded Windows retry risk (`45e40fb`) | After PR `#28` merged cross-platform `msvcrt.locking`, `_is_staging_dir_locked()` still suppressed unexpected `OSError` as `False` (risking deletion of active staging dirs) and `_lock_file_blocking()` could spin indefinitely on `ERROR_ACCESS_DENIED` (`winerror=5`) or stuck locks. | Switched `_is_staging_dir_locked()` to `r+b` fail-closed handling (preserving `FileNotFoundError` as `False`), added `_is_win32_transient_lock_error()` + bounded wait timeout, and handled POSIX `EACCES`/`EAGAIN` non-blocking contention cleanly. | Regression suite in [`test_cache_locking.py`](../../tests/stage2/test_cache_locking.py) & native Windows runtime check (`WIN32_NATIVE_HARDENING_OK`) |

---

## 9. Testing & Verification Summary

- **Post-PR `#28` Offline Validation (`b/cache-lock-hardening`, Lenovo WSL)**: `589 passed` (`15` deselected, `1` warning via `uv run pytest -q`), `253 passed` (`15` deselected) under `tests/stage2 tests/security`, `124 passed` (`1` warning) under `tests/integration`, `5/5` locking tests in `tests/stage2/test_cache_locking.py`, Ruff (`0` errors across lint and formatting), Mypy (`0` errors across host, `--platform win32`, and `--platform linux`), Import Linter (`1 kept, 0 broken`), contract/API schema checks, and `103/103` automation dry-run checks in [`test-dry-run.sh`](../../docker/vm/test-dry-run.sh). (Pre-merge Stage 2 baseline on `b/fix-docker` recorded `331 passed` overall and `240 passed` under `tests/stage2 tests/security`.)
- **Targeted Native Windows 11 Runtime Verification (`Python 3.12.10`)**: Executed targeted native Windows verification of `cache.py` (`msvcrt.locking` cross-process contention, active staging directory protection during `clear()`, bounded `TimeoutError`, `r+b` `FileNotFoundError` non-phantom behavior, and non-transient `ERROR_ACCESS_DENIED` classification → `WIN32_NATIVE_HARDENING_OK`), loading `cache.py` directly with `mesh.runner.envdetect` stubbed because third-party dependencies reside in WSL `.venv`. Full native Windows `pytest` execution remains pending.
- **Live Docker & Live Phase A Proxy Runs (HP Victus, Native Persistent Ubuntu 24.04.5)**: Historical verification runs recorded rootless Docker verification, building all 4 images, `14/14` offline-network Docker tests (`20261222-024428`), and separate live Phase A `typing-extensions==4.12.2` proxy + cache verification (`1 passed in 24.12s` after Squid config fixes). See complete evidence ledger and caveats in [`docs/verification/stage2-member-b.md`](../verification/stage2-member-b.md).

---

## 10. File-by-File Contribution Inventory

- **Runner Core (`src/mesh/runner/`)**:
  - [`__init__.py`](../../src/mesh/runner/__init__.py) — Public runner & cache exports
  - [`checkout.py`](../../src/mesh/runner/checkout.py) — Safe SHA-pinned shallow Git checkout
  - [`envdetect.py`](../../src/mesh/runner/envdetect.py) — Static manifest & AST-only environment detection
  - [`cache.py`](../../src/mesh/runner/cache.py) — Content-addressed immutable cache, streaming tar validation, locking, LRU eviction
  - [`sandbox.py`](../../src/mesh/runner/sandbox.py) — Two-phase Docker lifecycle, security validator, streaming attach, timeout/output limits, cache integration
  - [`claim_runner.py`](../../src/mesh/runner/claim_runner.py) — `ClaimRunner` implementation, verdict assembly, `JsonlRunEventSink` events
- **Judge Core (`src/mesh/judge/`)**:
  - [`__init__.py`](../../src/mesh/judge/__init__.py) — Judge public API exports
  - [`parsers.py`](../../src/mesh/judge/parsers.py) — Subprocess-timed regex, JSONPath, and CSV cell extractors
  - [`units.py`](../../src/mesh/judge/units.py) — `Decimal` fraction/percent unit normalizer
  - [`tolerance.py`](../../src/mesh/judge/tolerance.py) — Resolution-aware `ROUND_HALF_UP` tolerance engine
  - [`classifier.py`](../../src/mesh/judge/classifier.py) — Deterministic failure classification & traceback extraction
- **Docker Infrastructure (`docker/`)**:
  - [`Dockerfile.py310`](../../docker/Dockerfile.py310), [`Dockerfile.py311`](../../docker/Dockerfile.py311), [`Dockerfile.py312`](../../docker/Dockerfile.py312) — Non-root `10001:10001` Python + `uv` sandbox images
  - [`egress-proxy/Dockerfile`](../../docker/egress-proxy/Dockerfile), [`squid.conf`](../../docker/egress-proxy/squid.conf), [`allowlist.txt`](../../docker/egress-proxy/allowlist.txt) — Strict Phase A Squid allowlist proxy
  - [`vm/mesh-vm.sh`](../../docker/vm/mesh-vm.sh), [`vm/test-dry-run.sh`](../../docker/vm/test-dry-run.sh) — Supervised VM/Ubuntu Docker verification & dry-run self-test suite
- **Stage 2 & Security Suites (`tests/stage2/`, `tests/security/`)**:
  - Stage 2 tests (`14` Python modules): [`conftest.py`](../../tests/stage2/conftest.py), [`test_checkout.py`](../../tests/stage2/test_checkout.py), [`test_envdetect.py`](../../tests/stage2/test_envdetect.py), [`test_fixtures.py`](../../tests/stage2/test_fixtures.py), [`test_dependency_cache.py`](../../tests/stage2/test_dependency_cache.py), [`test_sandbox.py`](../../tests/stage2/test_sandbox.py), [`test_sandbox_docker.py`](../../tests/stage2/test_sandbox_docker.py), [`test_phase_a_proxy_docker.py`](../../tests/stage2/test_phase_a_proxy_docker.py), [`test_stage2_docker_mode.py`](../../tests/stage2/test_stage2_docker_mode.py), [`test_claim_runner.py`](../../tests/stage2/test_claim_runner.py), [`test_judge_parsers.py`](../../tests/stage2/test_judge_parsers.py), [`test_judge_units.py`](../../tests/stage2/test_judge_units.py), [`test_judge_tolerance.py`](../../tests/stage2/test_judge_tolerance.py), [`test_judge_classifier.py`](../../tests/stage2/test_judge_classifier.py)
  - Security tests (`6` Python modules): [`conftest.py`](../../tests/security/conftest.py), [`test_mutations.py`](../../tests/security/test_mutations.py), [`test_private_data_classification.py`](../../tests/security/test_private_data_classification.py), [`test_sandbox_redteam_docker.py`](../../tests/security/test_sandbox_redteam_docker.py), [`test_sandbox_static.py`](../../tests/security/test_sandbox_static.py), [`test_security_docker_mode.py`](../../tests/security/test_security_docker_mode.py)
- **Benchmark Mutations & Toy Fixtures (`benchmark/mutations/`, `fixtures/repos/`)**:
  - Config & harness (`10` attributed files): [`config.yaml`](../../benchmark/mutations/config.yaml), [`common.py`](../../benchmark/mutations/common.py), [`run_all.py`](../../benchmark/mutations/run_all.py), [`mutate_control.py`](../../benchmark/mutations/mutate_control.py), [`mutate_table_number.py`](../../benchmark/mutations/mutate_table_number.py), [`mutate_dependency_pin.py`](../../benchmark/mutations/mutate_dependency_pin.py), [`mutate_flag_rename.py`](../../benchmark/mutations/mutate_flag_rename.py), [`mutate_seed_split.py`](../../benchmark/mutations/mutate_seed_split.py), [`mutate_private_dataset.py`](../../benchmark/mutations/mutate_private_dataset.py), [`mutate_timeout.py`](../../benchmark/mutations/mutate_timeout.py)
  - Toy repositories (`14` fixture directories, `28` attributed `eval.py` + `README.md` files under [`fixtures/repos/`](../../fixtures/repos/)): `toy_honest`, `toy_noreqs`, `toy_pyproject`, `toy_phase_a_proxy`, `toy_missing_flag`, `toy_private_dataset`, `toy_net_phase_b`, `toy_host_read`, `toy_fork_bomb`, `toy_infinite_loop`, `toy_stdout_flood`, `toy_ro_rootfs_write`, `toy_docker_socket`, `toy_oom_bomb`
- **Documentation (`6` files)**: [`AUTHORS.md`](../../AUTHORS.md), [`docs/stage2.md`](../stage2.md), [`docs/contributions/arnab-patra.md`](arnab-patra.md), [`docs/verification/stage2-member-b.md`](../verification/stage2-member-b.md), [`README.md`](../../README.md), [`CONTRIBUTORS.md`](../../CONTRIBUTORS.md)

### Files Intentionally Excluded from Inline Header Comments

The `12` tracked files below are within Member B directories but intentionally carry **no inline attribution headers** so machine parsers, cryptographic checksums, PEP 561 contracts, and directory placeholders remain untouched:

| File | Reason for Exclusion |
| --- | --- |
| [`docker/egress-proxy/allowlist.txt`](../../docker/egress-proxy/allowlist.txt) | Direct Squid `dstdomain` ACL input; preserves exact live-verified SHA-256 (`b3fe6a97...`) and allowlist equality assertions |
| [`docker/egress-proxy/squid.conf`](../../docker/egress-proxy/squid.conf) | Direct Squid 6.14 configuration; preserves exact live-verified SHA-256 (`0da86aef...`) |
| `fixtures/repos/toy_honest/requirements.txt`, `fixtures/repos/toy_phase_a_proxy/requirements.txt`, `fixtures/repos/toy_pyproject/pyproject.toml` (`3` files) | Synthetic repository dependency manifests parsed by `envdetect.py`/`pip`/`mutate_dependency_pin.py` and hashed by `DependencyCache` |
| `src/mesh/runner/py.typed`, `src/mesh/judge/py.typed` (`2` files) | PEP 561 empty marker files (must remain `0` bytes) |
| `benchmark/mutations/.gitkeep`, `docker/.gitkeep`, `fixtures/repos/.gitkeep`, `tests/security/.gitkeep`, `tests/stage2/.gitkeep` (`5` files) | `0`-byte directory placeholders created in `origin/main` repository scaffold |

---

## 11. Complete Chronological Git Contribution History (`origin/main..HEAD`)

All `17` historical Stage 2 commits below through `03dd256` on `b/fix-docker` (plus subsequent pre-merge compatibility/documentation commits on top) are authored and committed solely by `arnabbyte`:

| Hash | Kind | Author | Subject & Components |
| --- | --- | --- | --- |
| `a027ec3` | Functional | `arnabbyte` | `feat(runner): add safe checkout, env detection, and toy fixtures` (`checkout.py`, `envdetect.py`, 3 base toy repos, tests) |
| `eccca2b` | Functional | `arnabbyte` | `feat(runner): add hardened two-phase Docker sandbox runner` (`sandbox.py`, Dockerfiles, Squid proxy, `test_sandbox.py`, `test_sandbox_docker.py`) |
| `a69a31d` | Functional | `arnabbyte` | `feat(judge): add parsers, unit normaliser, tolerance engine, and property tests` (`parsers.py`, `units.py`, `tolerance.py`, tests) |
| `113a62f` | Functional | `arnabbyte` | `style(stage2): satisfy repo ruff and mypy settings` (lint/type cleanups across `runner`, `judge`, `tests/stage2`) |
| `3f873c3` | Functional | `arnabbyte` | `feat(runner): add SandboxClaimRunner with verdict assembly and event sink` (`claim_runner.py`, `classifier.py`, `parsers.py`, tests) |
| `6129519` | Functional | `arnabbyte` | `test(security): add red-team repos, mutation injectors and stage2 docs` (`benchmark/mutations/`, 10 fixtures, `tests/security/`, `docs/stage2.md`) |
| `656a21b` | Functional | `arnabbyte` | `fix(runner): harden Docker SDK streaming, timeout handling and integration tests` (SDK 7.2.0 fixes, strict mode, `test_sandbox_docker.py`, `docs/stage2.md`) |
| `542a898` | Functional | `arnabbyte` | `fix(stage2): harden sandbox attachment and failure classification` (pre-start `attach`, socket/`MISSING_FLAG` classifier fixes) |
| `ef83cd5` | Functional | `arnabbyte` | `chore(stage2): add Docker verification automation and documentation` (`mesh-vm.sh`, `test-dry-run.sh`, `docs/stage2.md`) |
| `a80f7c3` | Docs / Attribution | `arnabbyte` | `docs(stage2): credit Arnab Patra (@arnabbyte) and document team contributions` (`README.md`, `CONTRIBUTORS.md`, module headers) |
| `92d9647` | Docs / Attribution | `arnabbyte` | `docs(stage2): credit Arnab Patra (@arnabbyte) for Docker images and package modules` (Dockerfiles & `__init__.py` headers) |
| `9b3b6a9` | Functional | `arnabbyte` | `feat(stage2): add reusable dependency cache and live proxy verification coverage` (`cache.py`, `sandbox.py`, `toy_phase_a_proxy`, tests, `docs/stage2.md`) |
| `059fcd7` | Functional | `arnabbyte` | `fix(stage2): resolve Squid allowlist conflicts and disable ICMP pinger for rootless Docker` (`allowlist.txt`, `squid.conf`, `test_sandbox.py`) |
| `4662f4d` | Docs / Attribution | `arnabbyte` | `docs(stage2): document Arnab Patra's engineering contributions, authorship and verification evidence` (`arnab-patra.md`, `stage2-member-b.md`, scripts, mutations, test suites) |
| `c3eec0a` | Docs / Attribution | `arnabbyte` | `docs(stage2): credit Arnab Patra (@arnabbyte) as primary Stage 2 contributor and link mesh-b` (standardized attribution headers across 51 files) |
| `8180d88` | Docs / Attribution | `arnabbyte` | `docs(stage2): complete Arnab Patra's contribution attribution and engineering ownership documentation` (`config.yaml` & 14 `fixtures/repos/*` attribution, excluded files table) |
| `03dd256` | Docs / Attribution | `arnabbyte` | `docs(stage2): feature Arnab Patra (@arnabbyte) in the README and link contributions to source and tests` (`AUTHORS.md`, `README.md`, `CONTRIBUTORS.md`) |

Subsequent upstream & local post-merge history (kept distinct to preserve accurate attribution):
- **Merged on `origin/main`**: PR `#24` (`b/stage2` `5c05970`, merged at `a5026c9`) integrated Arnab Patra's Stage 2 implementation, cache-hit `PhaseStartedPayload`/`LogLinePayload` fixes, `OutputSpec.occurrence` support, and Windows `force_rmtree`/`as_posix()` cleanup; PR `#28` (`b4ac4d6`, merged by `@Alpha-gh` at `45e40fb`) added cross-platform `msvcrt.locking` / `fcntl.flock` cache locking (`test_cache_locking.py`), resolved `mypy --platform win32`, and aligned parser helper `occurrence="only"` defaults.
- **Independent local development (unmerged)**: Local branch `b/fix-windows-cache-typing` (`95a06c0`, `389cc72`) implemented parallel Windows `msvcrt.locking`, `win32` Mypy typing, and parser default fixes independently before PR `#28` landed on `origin/main`; retained locally to preserve commit history without duplicating PR `#28`.
- **Follow-up hardening branch (`b/cache-lock-hardening`)**: Built on `45e40fb` to add Arnab Patra's fail-closed `_is_staging_dir_locked()` error handling, `ERROR_ACCESS_DENIED` / bounded wait loop guards, POSIX contention errno handling, regression tests (`test_cache_locking.py`), and updated verification docs.

---

## 12. Known Limitations & Remaining Work

### Known Limitations
- **CPU-only sandbox**: Claims with `needs.gpu=True` short-circuit to `UNVERIFIABLE_NO_ARTIFACTS / GPU_REQUIRED`.
- **Repository Dockerfiles ignored**: `detect_env` maps strictly to Stage 2 Python base images (`3.10`/`3.11`/`3.12`).
- **No-dependencies path uncached**: Repos with `strategy == "none"` and zero declared artifacts skip host caching (`cache_hit=False`).
- **`CSV_CELL` contract scope**: Under frozen contracts v0.1 (`OutputSpec` has `kind` and `pattern` only), `CSV_CELL` reads CSV text from stdout/stderr using assumed patterns (JSON object, `<row>:<column>`, or `<column>`).
- **Deviation in live environment**: Live Docker verification ran on native persistent Ubuntu 24.04.5 on HP Victus rather than the originally specified VirtualBox VM.

### Pending Work & Teammate Dependencies
1. **Member A (Stage 1)**: Confirm `OutputKind.CSV_CELL` pattern convention and stream-vs-file expectation (`src/mesh/extractor` and `src/mesh/ingest` are merged on `origin/main`).
2. **Member C (Platform & Integration)**: Wire `SandboxClaimRunner.configure_job(repo, job_id, runs_root)` into `mesh.eval.harness.run_evaluation` (`src/mesh/orchestrator/engine.py` already calls `configure_job` on `origin/main`) and optionally add `.mesh-cache/` to `.gitignore`.
3. **5-Repository Public Pilot & Live Mutation Evaluation**: Run the 5-repository pilot plan and live mutated pilot benchmark documented in [`docs/stage2.md`](../stage2.md#12-benchmark-mutations--five-repository-pilot-verification-plan) inside a rootless Docker environment after integration.

---

## 13. Reproduction Instructions

1. **Offline Validation (WSL / CI)**:
   ```bash
   uv sync --frozen
   uv run pytest -q
   uv run pytest tests/stage2 tests/security -q
   uv run ruff check src/ tests/
   uv run mypy src/
   uv run lint-imports
   uv run python -m mesh.contracts.export_schema --check
   bash docker/vm/test-dry-run.sh
   ```
2. **Live Rootless Docker 14-Test Suite (Isolated Ubuntu / VM)**:
   ```bash
   bash docker/vm/mesh-vm.sh check
   bash docker/vm/mesh-vm.sh build
   bash docker/vm/mesh-vm.sh smoke
   bash docker/vm/mesh-vm.sh test
   bash docker/vm/mesh-vm.sh report
   ```
3. **Opt-In Live Phase A Proxy & Dependency Cache Integration Test**:
   ```bash
   export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
   MESH_ALLOW_LIVE_PROXY_TESTS=1 MESH_REQUIRE_DOCKER=1 \
     uv run pytest -m network tests/stage2/test_phase_a_proxy_docker.py -v
   ```
4. **Generate Deterministic Mutation Benchmark Cases**:
   ```bash
   uv run python benchmark/mutations/run_all.py \
     --config benchmark/mutations/config.yaml \
     --cases-dir /tmp/mesh-mutated-cases \
     --repos-dir /tmp/mesh-mutated-repos
   ```
