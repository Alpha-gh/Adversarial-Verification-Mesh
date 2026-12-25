# Stage 2 Verification Evidence Ledger (Member B)

**Member B — Primary Contributor, Stage 2** (`Sandbox Runner and Deterministic Judge Lead`) · [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) · **Branch**: `b/fix-docker` · **Contribution Record**: [arnab-patra.md](../contributions/arnab-patra.md)

This document records the verification evidence across two distinct environments (offline WSL development and live rootless Docker execution on Ubuntu) and separates verified results from remaining pending integration work.

---

## 1. Environment Separation & Deviation Disclosure

| Environment | Purpose | Network / Docker | Notes |
| --- | --- | --- | --- |
| **Lenovo WSL2 (Ubuntu)** | Offline development, mocked SDK tests, property tests, Ruff, Mypy, Import Linter, schema check, automation dry-run self-tests | Offline only (`not docker and not network`) | Primary development host |
| **HP Victus — Native Persistent Ubuntu 24.04.5 LTS** | Real rootless Docker image builds, 14-test isolated containment suite, live Phase A Squid proxy + dependency cache test | Rootless Docker 29.10.2, cgroup v2 (`systemd`), opt-in live network | **Deviation**: Native persistent Ubuntu 24.04.5 on a separate machine was used instead of the originally specified Windows VirtualBox VM due to host Hyper-V/NEM soft-lockup freezes in VirtualBox. |

---

## 2. Offline Verification Results (Lenovo WSL)

Executed on Lenovo WSL with the project Python 3.11 environment across all code, cache, Squid configuration, attribution, and documentation updates:

| Check | Command | Outcome | Notes |
| --- | --- | --- | --- |
| Full offline suite | `uv run pytest -q` | **331 passed, 15 deselected** | Deselects `14` `docker` + `1` `network` tests by default |
| Stage 2 & security offline suite | `uv run pytest tests/stage2 tests/security -q` | **240 passed, 15 deselected** | Covers runner, cache, judge, checkout, envdetect, mutations, static security |
| Linter | `uv run ruff check src/ tests/` | **Passed (0 errors)** | Covers `src/` and `tests/` |
| Type checker | `uv run mypy src/` | **Passed (47 source files, 0 issues)** | Includes strict contracts checks |
| Architecture boundary | `uv run lint-imports` | **1 kept, 0 broken** | `mesh.runner` and `mesh.judge` never import `mesh.llm` |
| Schema export drift | `uv run python -m mesh.contracts.export_schema --check` | **Passed** | Frozen contracts v0.1 / v1.1 unchanged |
| VM automation self-tests | `bash docker/vm/test-dry-run.sh` | **103 passed, 0 failed** | Dry-run, kernel parsing, JUnit check, redaction, cleanup checks |
| Python AST / docstring invariance | Automated `ast.dump` & `ast.get_docstring` diff vs `HEAD` | **Passed (0 behavior changes)** | Confirms attribution edits added comments only |
| Docker test inventory | `uv run pytest --collect-only -m docker -q tests/stage2 tests/security` | **14 collected (241 deselected)** | Exact 14-test offline-network Docker suite |
| Live proxy test inventory | `uv run pytest --collect-only -m network -q` | **1 collected (345 deselected)** | Opt-in `test_live_phase_a_proxy_install_verdict_cleanup_and_cache` |

---

## 3. Historical Live Docker Verification (HP Victus — Run `20261222-024428`)

Previously recorded on HP Victus running native persistent Ubuntu 24.04.5 with rootless Docker (`docker/vm/mesh-vm.sh`):

- **Rootless Docker check**: Passed (non-root user, `$XDG_RUNTIME_DIR/docker.sock`, cgroup v2 `systemd` driver).
- **Image builds**: All 4 Stage 2 images (`mesh/sandbox-py310:latest`, `mesh/sandbox-py311:latest`, `mesh/sandbox-py312:latest`, `mesh/egress-proxy:latest`) built successfully.
- **Preliminary smoke gate**: Passed (`test_docker_toy_noreqs_sandbox_smoke`).
- **Offline-network Docker suite (`-m docker`)**: **14 / 14 passed** (4 attachment/smoke tests + 10 red-team security containment tests).
- **Resource & cleanup audit**: Zero leftover containers, volumes, networks, or ephemeral `mesh-phase-b-*` images.
- **Overall report**: **`PASS`** (Run ID: `20261222-024428`).

> [!IMPORTANT]
> **Sequence Caveat**: The `14/14` Docker suite run (`20261222-024428`) completed **before** commit `059fcd7` (which updated `docker/egress-proxy/allowlist.txt`, `docker/egress-proxy/squid.conf`, and `tests/stage2/test_sandbox.py`). The 14-test suite has **not** been re-run across the entire final commit `059fcd7`; only the separate live Phase A proxy test ran after rebuilding the corrected proxy image.

---

## 4. Separate Live Phase A Dependency Install & Cache Verification (HP Victus)

Executed separately on HP Victus (`MESH_ALLOW_LIVE_PROXY_TESTS=1 MESH_REQUIRE_DOCKER=1 uv run pytest -m network tests/stage2/test_phase_a_proxy_docker.py -v`) against `fixtures/repos/toy_phase_a_proxy`:

1. **Initial Run Failure & Root Cause**:
   - Squid 6.14 inside `mesh/egress-proxy` aborted at startup due to overlapping `dstdomain` entries in `docker/egress-proxy/allowlist.txt`:
     - `ERROR: '.pypi.org' is a subdomain of 'pypi.org'`
     - `FATAL: Bungled /etc/squid/squid.conf line 9`
   - Without a running proxy, Phase A dependency resolution failed on DNS lookup.
2. **Correction Applied & Proxy Rebuilt**:
   - Removed overlapping entries in [`allowlist.txt`](../../docker/egress-proxy/allowlist.txt), leaving 9 non-overlapping domain patterns.
   - Added `pinger_enable off` in [`squid.conf`](../../docker/egress-proxy/squid.conf) so Squid does not attempt to spawn an optional ICMP helper inside capability-dropped containers (`cap_drop=["ALL"]`).
   - Tightened [`test_sandbox.py`](../../tests/stage2/test_sandbox.py#L556-L587) to exact set equality on all 9 entries.
   - Rebuilt `mesh/egress-proxy:latest` and verified Squid config validation passed.
3. **Passed Live Verification Result**:
   - Result: **1 passed in 24.12 seconds** (`test_live_phase_a_proxy_install_verdict_cleanup_and_cache`).
   - **Verified behaviors**:
     - Live uncached PyPI installation of pinned `typing-extensions==4.12.2` through Squid allowlisted proxy during Phase A.
     - Package installed in `/opt/venv` and importable inside Phase B.
     - Phase B remained strictly offline (`PHASE_B_NETWORK_BLOCKED=1`).
     - Warm run reused the host dependency cache cleanly (`cache_hit=True`), skipped Phase A network install, produced `MATCH_WITHIN_TOLERANCE / IN_BAND`, recorded package versions in `Verdict.env.packages`, and cleaned up all Docker resources.

---

## 5. Previously Recorded Evidence Artifact Checksums

The raw HP Victus test logs, JUnit XML, and generated report remain outside the Git repository to avoid committing machine-specific logs or host paths. Their previously recorded SHA-256 checksums are listed below as **historical unverified-on-host references** (not independently re-hashed on WSL because the raw HP output files are not stored in this workspace):

| Artifact | Previously Recorded SHA-256 | Storage Note |
| --- | --- | --- |
| Live Phase A verification log | `76ba17e1972476d2e30c46c1ce6dec5546e75fbfd17cb5ec1ab7565c23fef1cf` | Held outside Git on test host |
| Live Phase A JUnit XML | `58b3200fc214adf87e45de8748957b1964fa4db34632d043d30f8e6ecd1e81b0` | Held outside Git on test host |
| Docker verification report (`20261222-024428`) | `ac8bac490e3b3eec8015cf211f7ff21ca25fcc9fbdb9009ebfce5b0f427effc0` | Held outside Git on test host |

---

## 6. Pending Verification & Cross-Team Integration Work

The following items are **not yet executed** and are explicitly left open:

1. **Full Live Docker Revalidation After `059fcd7`**: Optional fresh run of `mesh-vm.sh` (`build` + `smoke` + 14/14 `-m docker`) together with `-m network` on the exact final commit in a rootless Docker environment.
2. **Five-Repository Public Pilot Evaluation**: Execute the 5-repository pilot plan defined in [`stage2.md`](../stage2.md#five-repository-pilot-verification-plan-pending-real-repo-execution-in-vm).
3. **Live Mutated-Pilot Benchmark Validation**: Apply the 8 seeded mutation scenarios against real pilot repository clones in an isolated Docker environment.
4. **Member A Coordination**: Confirm `OutputKind.CSV_CELL` pattern convention and stream-vs-file semantics once `src/mesh/extractor` is implemented.
5. **Member C Coordination**: Wire `SandboxClaimRunner.configure_job(...)` into `mesh.orchestrator` and `mesh.eval.harness.run_evaluation` *(resolved on `main`: both `src/mesh/orchestrator/engine.py` and `src/mesh/eval/harness.py` now invoke `configure_job`)* and run full integrated team CI.
