# Stage 2 Documentation (Sandbox Runner, Judge, Red-Team & Mutations)

**Member B — Primary Contributor, Stage 2** (`Sandbox Runner and Deterministic Judge Lead`) · [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) · [arnabbyte/mesh-b](https://github.com/arnabbyte/mesh-b) (private) · [Contribution record](contributions/arnab-patra.md) · [Verification ledger](verification/stage2-member-b.md) · [Team contributors](../CONTRIBUTORS.md#stage-2-contributions--member-b)

Stage 2 (`mesh.runner` and `mesh.judge`) executes pinned public repositories inside a hardened two-phase rootless Docker sandbox and evaluates extracted numeric claims deterministically with zero LLM calls.

## 1. Environments & Workflows (WSL Offline vs. VM Live Docker)

Stage 2 uses two strictly separated environments:

- **WSL Development Environment (Offline Only)**: Edit code, run mocked unit/static tests, Ruff, MyPy, and Import Linter. **Do not install, start, or connect to Docker Engine in WSL.**
- **Isolated VirtualBox VM (`[VM ONLY]`)**: Ubuntu Server 24.04.5 LTS with rootless Docker Engine, system-wide Docker masked, 4 vCPUs, ~3.8 GiB usable RAM, and cgroup v2 CPU/memory/PID controllers enabled. All `@pytest.mark.docker` tests and real container runs happen only inside this VM.

### Python 3.11 Setup via `uv`
Repository `.python-version` pins `3.11` (`pyproject.toml` requires `>=3.11,<3.12`):

```bash
uv python install 3.11
uv sync --frozen
```

In an already-provisioned offline environment (such as WSL), use `--offline --frozen`:

```bash
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src/mesh/runner src/mesh/judge
uv run --offline --frozen lint-imports
```

### Offline Tests (WSL & Default CI)
`docker` and `network` markers are deselected by default in `pyproject.toml` (`addopts = "-m 'not docker and not network'"`):

```bash
uv run --offline --frozen pytest tests/stage2 tests/security -q
uv run --offline --frozen pytest -q
```

### `[VM ONLY]` Rootless Docker Environment Verification
Verify rootless Docker inside the VM without enabling system-wide Docker or adding the user to a `docker` group:

```bash
systemctl --user status docker --no-pager
docker context show
docker info --format '{{.SecurityOptions}} {{.CgroupDriver}} {{.CgroupVersion}}'
ls -la "$XDG_RUNTIME_DIR/docker.sock"
```

Do not assume a fixed UID of `1000`; always reference `$XDG_RUNTIME_DIR/docker.sock` rather than hardcoding `/run/user/1000/docker.sock`.

### `[VM ONLY]` Python Docker SDK Connectivity Verification
Docker CLI context (`rootless`) does not automatically guarantee `DOCKER_HOST` is exported for every process. Export `DOCKER_HOST` explicitly if needed and verify SDK connectivity:

```bash
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
uv run python -c "import docker; c = docker.from_env(); print(c.ping()); c.close()"
```

### `[VM ONLY]` Sandbox & Proxy Image Prerequisites
Build the three Python sandbox base images and the Squid egress proxy image locally inside the VM before running Docker-marked tests:

```bash
docker build -f docker/Dockerfile.py310 -t mesh/sandbox-py310:latest docker
docker build -f docker/Dockerfile.py311 -t mesh/sandbox-py311:latest docker
docker build -f docker/Dockerfile.py312 -t mesh/sandbox-py312:latest docker
docker build -f docker/egress-proxy/Dockerfile -t mesh/egress-proxy:latest docker/egress-proxy
```

### `[VM ONLY]` Live Integration & Strict Docker Test Execution
Run Docker-marked tests inside the VM with `MESH_REQUIRE_DOCKER=1` so an unavailable daemon fails loudly instead of silently skipping:

```bash
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
MESH_REQUIRE_DOCKER=1 uv run pytest -m docker tests/stage2 tests/security -q
```

- **Strict mode (`MESH_REQUIRE_DOCKER=1`)**: Activates **only** when `MESH_REQUIRE_DOCKER` equals exact `"1"` and `docker`-marked tests are selected. If the daemon is unreachable, `pytest` fails with a redacted endpoint diagnostic (stripping URL credentials and query strings). Unset, `"0"`, `"true"`, `"yes"`, or any other value preserves the default `pytest.skip(...)` behavior.
- **Smoke test memory cap (`MESH_DOCKER_TEST_MEM_MB`)**: `tests/stage2/test_sandbox_docker.py` defaults to `1024` MiB (`1024 MiB` memory and swap, preserving CPU, PID, and timeout limits) so it fits safely within the VM's ~3.8 GiB usable RAM. Override if needed for testing (positive integer MiB only), e.g.:

```bash
MESH_REQUIRE_DOCKER=1 MESH_DOCKER_TEST_MEM_MB=1024 \
  uv run pytest -m docker tests/stage2/test_sandbox_docker.py -q
```

### `[VM ONLY]` Resource Cleanup Verification
After live Docker runs, confirm no temporary `mesh` containers, volumes, networks, or committed `mesh-phase-b-*` images remain:

```bash
docker ps -a --filter "label=mesh.job_id"
docker volume ls --filter "label=mesh.job_id"
docker network ls --filter "label=mesh.job_id"
docker images "mesh-phase-b-*"
```

### Troubleshooting Unavailable Docker Connections & Skipped Tests
- **Tests silently skipped with `Docker daemon is not available`**:
  - Ensure `-m docker` was passed and `MESH_REQUIRE_DOCKER=1` is exported so misconfigured daemon connections fail immediately.
  - Ensure `DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"` is set (or `~/.docker/config.json` `currentContext` is `rootless`), because `docker.from_env()` falls back to `unix:///var/run/docker.sock` if neither `DOCKER_HOST` nor an active CLI context points to the rootless socket.
  - Confirm `systemctl --user is-active docker` is `active` inside the VM. Never enable system-wide `docker.service` or add the user to the `docker` group.
- **Base image missing errors (`ImageNotFound`)**: Rebuild `mesh/sandbox-py310:latest`, `mesh/sandbox-py311:latest`, `mesh/sandbox-py312:latest`, and `mesh/egress-proxy:latest` using the build commands above.

> **Safety rule**: Never execute or import anything under `fixtures/repos/` directly on the host machine. Every hostile `eval.py` also checks for `/.dockerenv` or `/run/.containerenv` and exits immediately if run outside a container.

### Benchmark Mutation Injectors
`benchmark/mutations/` is driven by `benchmark/mutations/config.yaml`. Both `--cases-dir` and `--repos-dir` are required CLI arguments (never writing into `benchmark/cases/` automatically):

```bash
uv run python benchmark/mutations/run_all.py \
  --config benchmark/mutations/config.yaml \
  --cases-dir /tmp/mesh-mutated-cases \
  --repos-dir /tmp/mesh-mutated-repos
```

Each individual injector (for example `mutate_control.py`, `mutate_table_number.py`, `mutate_dependency_pin.py`, `mutate_flag_rename.py`, `mutate_seed_split.py`, `mutate_private_dataset.py`, `mutate_timeout.py`) can also be invoked directly with `--cases-dir` and `--repos-dir`.

To evaluate generated `BenchmarkCase` YAMLs with the evaluation harness:

```bash
MESH_RUNNER=mesh.runner:SandboxClaimRunner \
  uv run mesh eval --cases-dir /tmp/mesh-mutated-cases --use-registry-runner --output-dir runs/eval-mutated
```

*(Note: `benchmark/cases/` in git remains limited to the 6 base cases checked by `tests/integration/test_eval.py`.)*

---

## 2. Configuration

### Selecting the Stage 2 Runner
In `src/mesh/orchestrator/settings.py`, `StageRegistry.runner` defaults to `mesh.orchestrator.stubs:FakeClaimRunner`. Enable the real Stage 2 runner via TOML or environment variable:

```toml
[stages]
runner = "mesh.runner:SandboxClaimRunner"
```

or:

```bash
export MESH_RUNNER="mesh.runner:SandboxClaimRunner"
```

### `RunConfig` Defaults & Env Overrides (`settings.py`)
| Field | Default | Env Var | Notes |
| --- | --- | --- | --- |
| `timeout_s` | `600` | `MESH_CLAIM_TIMEOUT_S` | Phase B wall-clock cap (seconds) |
| `n_runs` | `1` | `MESH_N_RUNS` | Raised to `max(3, n_runs)` when `not (claim.entry.deterministic and claim.entry.seed is not None)` |
| `cache_dir` | `".mesh-cache"` | `MESH_CACHE_DIR` | Passed into `SandboxConfig.cache_dir` |
| `max_cpus` | `2.0` | — | Mapped to `nano_cpus = max(1, round(max_cpus * 1e9))` |
| `max_mem_mb` | `4096` | — | Mapped to `mem_limit` and `memswap_limit` in bytes (override via TOML `[run_config]` for low-RAM VMs) |
| `pids_limit` | `256` | — | Mapped to container `pids_limit` |
| `allowlist_hosts` | `["pypi.org", "files.pythonhosted.org", "huggingface.co", "github.com"]` | — | Passed to `SandboxConfig.allowlist_hosts` |
| `offline_phase_b` | `True` | — | Setting `False` raises `ValueError` |

### `[VM ONLY]` Recommended Initial VM Resource Configuration (1024 MiB)
Production defaults (`RunConfig.max_mem_mb = 4096` in `src/mesh/orchestrator/settings.py` and `DEFAULT_MEMORY_LIMIT = 4 GiB` in `src/mesh/runner/sandbox.py`) exceed the ~3.8 GiB usable RAM of the VirtualBox VM. Do not modify those defaults for VM testing; instead pass a TOML configuration via `--config` or `MESH_CONFIG`:

```toml
# /tmp/mesh-vm.toml
[stages]
runner = "mesh.runner:SandboxClaimRunner"

[run_config]
timeout_s = 300
n_runs = 1
max_cpus = 2.0
max_mem_mb = 1024
pids_limit = 256
offline_phase_b = true
```

Run `mesh eval` inside the VM using that config:

```bash
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
MESH_CONFIG=/tmp/mesh-vm.toml uv run mesh eval \
  --cases-dir /tmp/mesh-mutated-cases \
  --use-registry-runner \
  --output-dir runs/eval-mutated
```

(Or pass `--config /tmp/mesh-vm.toml` directly to `uv run mesh eval`.)

### `SandboxConfig` Defaults (`src/mesh/runner/sandbox.py`)
- `phase_a_timeout_seconds`: `300.0`
- `max_output_bytes`: `10 * 1024 * 1024` (10 MiB per stream)
- `tmpfs_size`: `"512m"`
- `seed`: `42` (overridden by `claim.entry.seed` when set)
- `cublas_workspace_config`: `":4096:8"`
- `BASE_IMAGE_MAP`:
  - `"3.10"` -> `"mesh/sandbox-py310:latest"`
  - `"3.11"` -> `"mesh/sandbox-py311:latest"`
  - `"3.12"` -> `"mesh/sandbox-py312:latest"`
- `EGRESS_PROXY_IMAGE`: `"mesh/egress-proxy:latest"`

---

## 3. Exact Docker Flags by Phase

All containers run as non-root `10001:10001` with `cap_drop=["ALL"]`, `security_opt=["no-new-privileges:true"]`, `auto_remove=False`, `tty=False`, `stdin_open=False`, and **only named Docker volumes** (host bind mounts and `docker.sock` / `podman.sock` / `containerd.sock` mounts are rejected by `validate_container_config`).

### Repo Volume Initialization (`mesh-init-<run_id>`)
- `image`: `<base_image>`
- `command`: `["/bin/true"]`
- `working_dir`: `"/repo"`
- `user`: `"10001:10001"`
- `network_mode`: `"none"`
- `read_only`: `True`
- `tmpfs`: `{}`
- `cap_drop`: `["ALL"]`
- `security_opt`: `["no-new-privileges:true"]`
- `mounts`: `/repo` -> `mesh-repo-<run_id>` (volume, `read_only=False`) populated via `put_archive`

### Phase A Egress Proxy (`mesh-proxy-<run_id>`)
- `image`: `"mesh/egress-proxy:latest"`
- `network_mode`: `external_network` (`"bridge"`) and attached to internal network `mesh-egress-<run_id>` (`driver="bridge"`, `internal=True`)
- `read_only`: `True`
- `tmpfs`: `{"/tmp": "rw,nosuid,nodev,size=64m", "/var/spool/squid": "rw,nosuid,nodev,size=32m"}`
- `cap_drop`: `["ALL"]`
- `security_opt`: `["no-new-privileges:true"]`

### Phase A Install & Artifact Prefetch (`mesh-phase-a-<run_id>`)
- `image`: `<base_image>`
- `command`: `["/opt/venv/bin/python", "-c", <phase_a_script>]`
- `working_dir`: `"/repo"`
- `user`: `"10001:10001"`
- `network_mode`: `"mesh-egress-<run_id>"` (`internal=True`)
- `read_only`: `False` (allows package installation into `/opt/venv` before `container.commit()` into `mesh-phase-b-<run_id>:latest`)
- `tmpfs`: `{"/tmp": "rw,nosuid,nodev,size=512m"}`
- `cap_drop`: `["ALL"]`
- `security_opt`: `["no-new-privileges:true"]`
- `mounts`: `/repo` -> `mesh-repo-<run_id>` (`read_only=True`), `/cache` -> `mesh-cache-<run_id>` (`read_only=False`)
- `pids_limit`, `mem_limit`, `memswap_limit`, `nano_cpus`: from `ResourceLimits`
- `environment`: `HTTP_PROXY`, `HTTPS_PROXY`, `http_proxy`, `https_proxy` = `"http://mesh-proxy-<run_id>:3128"`, `NO_PROXY="localhost,127.0.0.1"`, `PYTHONUNBUFFERED="1"`, `PYTHONDONTWRITEBYTECODE="1"`

### Phase B Offline Execution (`mesh-phase-b-<run_id>`)
- `image`: `"mesh-phase-b-<run_id>:latest"` (committed from Phase A, removed in `finally`)
- `command`: `list(argv)`
- `working_dir`: `"/repo"`
- `user`: `"10001:10001"`
- `network_mode`: `"none"`
- `read_only`: `True`
- `tmpfs`: `{"/tmp": "rw,nosuid,nodev,size=512m"}`
- `cap_drop`: `["ALL"]`
- `security_opt`: `["no-new-privileges:true"]`
- `mounts`: `/repo` -> `mesh-repo-<run_id>` (`read_only=True`), `/cache` -> `mesh-cache-<run_id>` (`read_only=True`), `/output` -> `mesh-output-<run_id>` (`read_only=False`)
- `pids_limit`, `mem_limit`, `memswap_limit`, `nano_cpus`: from `ResourceLimits`
- `environment`: `SEED`, `MESH_SEED`, `PYTHONHASHSEED`, `CUBLAS_WORKSPACE_CONFIG=":4096:8"`, `PYTHONUNBUFFERED="1"`, `PYTHONDONTWRITEBYTECODE="1"`, `HOME="/tmp"`, `HF_HUB_OFFLINE="1"`, `TRANSFORMERS_OFFLINE="1"`

---

## 4. Event Payloads

`SandboxClaimRunner` wraps events in the standard orchestrator envelope (`seq`, `ts`, `type`, `claim_id`, `payload`) and forwards them to `event_sink.emit(event)`:

| `type` | Emitted By | Exact `payload` Keys & Values |
| --- | --- | --- |
| `claim_started` | `run_in_sandbox` | `{"argv": list[str]}` |
| `phase_started` | `run_in_sandbox` | `{"phase": "A_install", "network": "allowlist"}`, `{"phase": "A_install", "network": "none"}` *(on cache hit)*, or `{"phase": "B_run", "network": "none"}` |
| `log_line` | `run_in_sandbox` | `{"stream": "stdout", "line": "[phase_a] cache hit <cache_key>; skipped proxy install/prefetch"}` *(on cache hit)* |
| `resource_sample` | `run_in_sandbox` | `{"cpu_pct": float, "mem_mb": float, "elapsed_s": float, "timeout_s": float}` |
| `verdict_ready` | `SandboxClaimRunner` | `{"verdict": str, "reason_code": str}` |

---

## 5. Verdict & Reason-Code Mapping

### Pre-Sandbox Short-Circuits (`SandboxClaimRunner.run`)
- `repo is None` or `RepoNotFoundError` -> `UNVERIFIABLE_NO_ARTIFACTS` / `NO_REPO`
- `claim.needs.gpu is True` -> `UNVERIFIABLE_NO_ARTIFACTS` / `GPU_REQUIRED`
- `claim.needs.artifacts` contains `private://...` -> `UNVERIFIABLE_NO_ARTIFACTS` / `PRIVATE_DATA`
- `CheckoutTimeoutError` -> `UNVERIFIABLE_NO_ARTIFACTS` / `TIMEOUT`
- `CheckoutError` / `DisallowedArtifactUrlError` -> `BUILD_FAILED` / `RUNTIME_ERROR` or `DEP_INSTALL_FAILED`

### Failure Classification (`mesh.judge.classifier.classify_failure`, in precedence order)
1. `timed_out` or `exit_code == 124` -> `UNVERIFIABLE_NO_ARTIFACTS` / `TIMEOUT`
2. `output_limit_exceeded` -> `BUILD_FAILED` / `RUNTIME_ERROR` (`traceback="output limit exceeded"`)
3. `oom_killed` or `exit_code == 137` or OOM pattern (`MemoryError`, `OutOfMemoryError`, `oom-killer`, `std::bad_alloc`, `Cannot allocate memory`, `Killed`) -> `UNVERIFIABLE_NO_ARTIFACTS` / `OOM`
4. CUDA/GPU error pattern -> `UNVERIFIABLE_NO_ARTIFACTS` / `GPU_REQUIRED`
5. Explicit private-data marker (`MESH_PRIVATE_DATA:`, `PRIVATE_DATA_REQUIRED`, `missing private dataset`, `private dataset ...`, `gated dataset ...`) -> `UNVERIFIABLE_NO_ARTIFACTS` / `PRIVATE_DATA` *(generic `FileNotFoundError` never maps here)*
6. Missing CLI flag (`unrecognized arguments`, `no such option:`, `unrecognized option`) -> `BUILD_FAILED` / `MISSING_FLAG`
7. Import error (`No module named`, `ModuleNotFoundError:`, `ImportError:`, `cannot import name`) -> `BUILD_FAILED` / `IMPORT_ERROR`
8. Dependency install failure (`phase == "A_install"` non-zero exit or resolver error) -> `BUILD_FAILED` / `DEP_INSTALL_FAILED`
9. Entrypoint not found (`exit_code == 127`, `can't open file`, `command not found`, or `No such file or directory` without a Python traceback) -> `BUILD_FAILED` / `ENTRYPOINT_NOT_FOUND`
10. Any other non-zero exit or Python traceback -> `BUILD_FAILED` / `RUNTIME_ERROR`
11. `exit_code == 0` with `metric_parsed=False` (including regex timeout, invalid occurrence, or multiple matches under `occurrence="only"` producing `"ambiguous match"`) -> `UNVERIFIABLE_NO_ARTIFACTS` / `METRIC_NOT_FOUND`

### Metric Evaluation (`mesh.judge.tolerance.evaluate_tolerance`)
- Any run within tolerance (effective band `max(configured_tol, 0.5 * reported_resolution)`) -> `MATCH_WITHIN_TOLERANCE` / `IN_BAND` (or `EXACT` when `tolerance.value == 0.0`).
- All runs completed with valid metrics, none in band, and no failure recorded -> `MISMATCH` / `OUTSIDE_BAND`.

---

## 6. Known Limits

- **No-deps Phase A is uncached**: Repositories with `strategy == "none"` and zero declared artifacts skip host cache creation (`cache_hit=False`) so lightweight/no-dep runs do not allocate host archive storage; repositories with dependencies or prefetched artifacts reuse the immutable cache in `SandboxConfig.cache_dir` across attempts and jobs.
- **CSV pattern formats unconfirmed**: `OutputKind.CSV_CELL` in `src/mesh/judge/parsers.py` (`_parse_csv_pattern`) uses assumed formats (JSON object, `<row>:<column>`, or `<column>`) and reads from stdout/stderr; both require confirmation with Stage 1 (Member A).
- **CPU-only sandbox**: Claims with `needs.gpu=True` short-circuit immediately to `UNVERIFIABLE_NO_ARTIFACTS / GPU_REQUIRED`.
- **Repository Dockerfiles ignored**: `detect_env` ignores any `Dockerfile*` inside checked-out repositories and maps solely to Stage 2 base images (`3.10`, `3.11`, `3.12`).
- **Member C runner-binding gap in `mesh.eval.harness` / `mesh.orchestrator`**: Neither `mesh.eval.harness.run_evaluation` nor `mesh.orchestrator` calls `SandboxClaimRunner.configure_job(repo, job_id, runs_root)` before `runner.run(claim, run_config)` yet; end-to-end automated CLI evaluation with `--use-registry-runner` depends on Member C wiring that call (or invoking `SandboxClaimRunner` directly per case).

---

## 7. Pre-Merge Checklist

- [ ] `uv run ruff check .` passes with 0 errors
- [ ] `uv run mypy src/mesh/runner src/mesh/judge` passes with 0 errors
- [ ] `uv run lint-imports` reports `Stage 2 (runner and judge) must not import mesh.llm KEPT`
- [ ] `uv run pytest tests/stage2 tests/security -q` passes (with `docker` and `network` deselected)
- [ ] `uv run pytest -q` passes across the whole repository
- [ ] Mutation scripts validate against `BenchmarkCase` & `contracts/schema/benchmark_case.schema.json` and produce byte-identical output on repeat runs
- [ ] `git diff --name-only` touches only allowed Stage 2 paths (`tests/security`, `benchmark/mutations`, `fixtures/repos`, `docs/stage2.md`, and confirmed bug fixes in `src/mesh/runner` / `src/mesh/judge`)
- [ ] Hostile fixture repos under `fixtures/repos/` were never executed or imported on the host

---

## 8. `[VM ONLY]` Automated VirtualBox VM Verification (`docker/vm/mesh-vm.sh`)

[`docker/vm/mesh-vm.sh`](../docker/vm/mesh-vm.sh) automates environment preflight, frozen dependency synchronization, sequential Docker image builds, smoke gating, sequential execution of all 14 `@pytest.mark.docker` tests, resource cleanup checks, kernel stability checks, and Markdown reporting inside the isolated Ubuntu VirtualBox VM with minimal manual typing.

### WSL Preparation vs. VM Execution
- **WSL2 (offline development & dry-run only)**: Develop scripts, run `docker/vm/test-dry-run.sh`, and preview planned commands with `MESH_VM_DRY_RUN=1`. `mesh-vm.sh` detects WSL (`/proc/sys/kernel/osrelease`, `/proc/version`, `WSL_DISTRO_NAME`, `WSL_INTEROP`) and **refuses live `check`, `setup`, `build`, `smoke`, and `test` execution inside WSL**.
- **VirtualBox VM (real Docker execution)**: Ubuntu Server 24.04 LTS (`2` vCPUs, ~`3.8 GiB` usable RAM, `40 GB` virtual disk, NAT networking, no shared clipboard/folders/SSH), rootless Docker Engine, cgroup v2 (`systemd` driver), `uv` at `$HOME/.uv-tools/bin/uv` (or `PATH`), and Python `3.11` (`uv python find 3.11` with `UV_PYTHON_DOWNLOADS=never`). Does not require a `.git/` directory inside `~/mesh`.

### Supported Commands & Supervised Execution Order
Run one stage at a time inside the VM and inspect the output before proceeding to the next command:

```bash
cd ~/mesh
bash docker/vm/mesh-vm.sh check
bash docker/vm/mesh-vm.sh setup
bash docker/vm/mesh-vm.sh check
bash docker/vm/mesh-vm.sh build
bash docker/vm/mesh-vm.sh smoke
bash docker/vm/mesh-vm.sh test
bash docker/vm/mesh-vm.sh report
```

*(You can also run `cd ~/mesh/docker/vm && bash mesh-vm.sh <command>`, or `bash docker/vm/mesh-vm.sh help`.)*

| Command | Purpose & Behavior |
|---|---|
| `check` | **Read-only preflight.** Creates no files or directories. Checks OS, kernel, non-root user, Boot ID, uptime, required project files, `uv` + Python `3.11` + `.venv` (`SETUP REQUIRED` if missing), rootless socket `$XDG_RUNTIME_DIR/docker.sock` (no fallback to `/var/run/docker.sock`), cgroup v2 (`cpu`, `memory`, `pids`), `docker` CLI + Python SDK `ping()`, RAM/disk thresholds, kernel stability, and leftover `mesh.job_id` / `mesh-phase-b-*` resources. |
| `setup` | Runs `uv sync --frozen` (using existing `uv` and Python `3.11`, `UV_PYTHON_DOWNLOADS=never`), validates `.venv` and Docker SDK `ping()`, logs duration to `$HOME/mesh-reports/<run_id>/setup.log`, and reminds you to re-run `check`. Requires VM PyPI access if wheels are not already cached. |
| `build` | Sequentially builds `mesh/sandbox-py310:latest`, `mesh/sandbox-py311:latest`, `mesh/sandbox-py312:latest` (context `docker/`) and `mesh/egress-proxy:latest` (context `docker/egress-proxy/`). Checks Boot ID, kernel health, RAM/disk, and daemon responsiveness before and after each build; stops immediately on first failure. Requires VM network access for Docker Hub, `ghcr.io`, and Ubuntu APT mirrors (`squid`, `ca-certificates`). |
| `smoke` | Runs only `tests/stage2/test_sandbox_docker.py::test_docker_toy_noreqs_sandbox_smoke` with `MESH_REQUIRE_DOCKER=1`, `MESH_DOCKER_TEST_MEM_MB=1024`, `-m docker`, and per-run `--junitxml`. Verifies JUnit XML shows 1 actual `PASS` (not skipped/deselected/xfailed) and verifies zero leftover Docker resources. |
| `test` | Requires a same-boot `smoke` `PASS`. Collects `-m docker` tests under `tests/stage2` and `tests/security`, verifies the exact 14-test inventory (1 smoke + 3 attach + 10 red-team), runs **one node ID at a time** with `MESH_REQUIRE_DOCKER=1` and `MESH_DOCKER_TEST_MEM_MB=1024`, checks JUnit XML, Docker cleanup, and kernel health after every node, and stops on the first failure/timeout/stall/cleanup leak. |
| `report` | Generates `$HOME/mesh-reports/<run_id>/report.md` from recorded metadata and logs without requiring a running Docker daemon. Never overwrites earlier run directories and marks incomplete/reboot-interrupted/unexecuted items honestly (`PASS`, `WARN`, `FAIL`, `UNKNOWN`, `NOT RUN`, `NOT COVERED`, `INTERRUPTED`). |

### Resource Thresholds, Timeouts & Environment Variables
- **Memory (`MemAvailable`)**: `< 768 MiB` = `FAIL`; `768–1023 MiB` = `WARN`; `>= 1024 MiB` = `PASS`.
- **Free disk space**: minimum `4 GiB` (`4096 MiB`) before `build`; minimum `2 GiB` (`2048 MiB`) before `smoke` and `test`.
- **Cgroup note**: Reading `/sys/fs/cgroup` and `docker info` confirms configuration only; actual resource limit enforcement is verified only by live VM Docker tests.
- **Environment variables**:
  - `MESH_REQUIRE_DOCKER=1`: Fail loudly in pytest if Docker daemon is unreachable.
  - `MESH_DOCKER_TEST_MEM_MB=1024`: Memory/swap cap (MiB) used by `tests/stage2/test_sandbox_docker.py`. *(Note: `tests/security/test_sandbox_redteam_docker.py` uses explicit per-test limits such as `256 MiB` and `64 MiB`.)*
  - `MESH_VM_DRY_RUN=1`: Preview planned commands safely (works in WSL; starts no heartbeat, contacts no Docker/network, writes no reports).
  - `MESH_VM_ACCEPT_UNKNOWN_KERNEL=1`: Temporary single-invocation override downgrading `UNKNOWN` kernel health to `WARN` (never overrides a confirmed `FAIL`).
  - `MESH_VM_BUILD_TIMEOUT_SECONDS=900`: Per-image build timeout in seconds (positive integer, default `900`).
  - `MESH_VM_TEST_TIMEOUT_SECONDS=180`: Per-test pytest timeout in seconds (positive integer, default `180`).
  - `MESH_VM_RUN_DIR=<path>`: Optional run directory override for `report`.

### Kernel Stability, Snapshots, Boot ID & Heartbeat Limitations
- **Boot ID tracking**: Every stage checks `/proc/sys/kernel/random/boot_id` and `/proc/uptime`. A reboot between stages preserves the previous run's logs, prevents silent continuation across boots, and requires a fresh preflight and new run sequence.
- **Unprivileged kernel log access**: `mesh-vm.sh` first tries `journalctl -k -b --no-pager`, then `dmesg` without `sudo`. If kernel logs are restricted for non-root users, kernel health is reported as `UNKNOWN` (blocking `build`, `smoke`, and `test`) and prints the exact manual command for you to run yourself:
  ```bash
  sudo dmesg -T > ~/kernel-now.log
  ```
- **Manual snapshot validation & freshness**: `$HOME/kernel-now.log` must be a readable, non-empty regular file (not a symlink) owned by you, containing recognizable kernel log lines, newer than current boot (`/proc/stat` `btime`), **at most 30 minutes old**, and **newer than the end of the previous heavy stage** (`build` -> refresh -> `smoke` -> refresh -> `test`). If a stage blocks with `UNKNOWN` because a fresh snapshot is needed, your completed progress in the current boot is preserved so you can run `sudo dmesg -T > ~/kernel-now.log` and resume cleanly. A static snapshot cannot prove no stall occurred during an in-progress build or test batch and is never classified as continuous monitoring.
- **Unknown override vs. confirmed failure**: Only exact `MESH_VM_ACCEPT_UNKNOWN_KERNEL=1` downgrades `UNKNOWN` -> `WARN` for that invocation. Confirmed stall patterns (`watchdog: BUG: soft lockup`, `rcu_preempt detected stalls`, etc.) produce `FAIL` and can never be overridden.
- **Heartbeat monitoring**: Heavy operations (`build`, `smoke`, `test`) run a 5-second background heartbeat loop stopped by `EXIT`/`INT`/`TERM` traps. A large heartbeat gap suggests a possible stall without proving it, and **a complete VM/hypervisor freeze stops both heartbeat monitoring and timeout enforcement**.

### Failure Handling, Cleanup & Reports
- On any failure, timeout, or cleanup leak, `mesh-vm.sh` stops immediately without auto-retrying.
- Cleanup verification inspects `label=mesh.job_id` (containers, volumes, networks) and `mesh-phase-b-*` temporary images only; it never runs `docker system prune` or deletes the 4 permanent base/proxy images.
- All logs, JUnit XML files, heartbeat logs, and `report.md` are stored outside the repository under `$HOME/mesh-reports/YYYYMMDD-HHMMSS/` with user-only permissions (`700`/`600`) and credential redaction.

### Coverage Limitation (`NOT COVERED`) & Remaining VM-Only Work
- **Real Phase A dependency installation through the allowlisted egress proxy: `NOT COVERED`.** All 11 toy repositories used by the 14 existing `@pytest.mark.docker` tests (`toy_noreqs` plus the 10 red-team fixtures) lack `requirements.txt`, `pyproject.toml`, and `environment.yml`, so Phase A runs with `strategy="none"`. Passing all 14 Docker-marked tests does **not** prove PyPI/proxy package installation in Phase A; verifying real Phase A dependency installation remains a separate future task.
- **Remaining VM-only work**: run `check` -> `setup` -> `check` -> `build` -> `smoke` -> `test` -> `report` inside the VirtualBox VM, confirm VM stability under real Docker workloads, and verify Phase A proxy dependency installation separately later.

### Minimal Read-Only VISO Transfer Procedure (Updated Files Only)
Because `~/mesh` is already extracted in the VM and requires no `.git/` directory, transfer only these 3 files when updating the VM:
- `docker/vm/mesh-vm.sh`
- `docker/vm/test-dry-run.sh`
- `docs/stage2.md`

1. **Mount read-only VISO in VirtualBox** (attach the transfer ISO/VISO in VirtualBox Optical Drive settings; no shared clipboard, shared folders, or drag-and-drop required).
2. **Mount and verify SHA-256 checksums inside the VM**:
   ```bash
   sudo mkdir -p /mnt/viso
   sudo mount -o ro /dev/sr0 /mnt/viso
   cd /mnt/viso && sha256sum -c mesh-vm-automation-p7.tar.gz.sha256
   ```
3. **Back up existing `docs/stage2.md` and extract safely into `~/mesh`**:
   ```bash
   cp ~/mesh/docs/stage2.md ~/docs-stage2.md.bak.$(date +%Y%m%d-%H%M%S)
   tar -xzf /mnt/viso/mesh-vm-automation-p7.tar.gz -C ~/mesh
   chmod +x ~/mesh/docker/vm/mesh-vm.sh ~/mesh/docker/vm/test-dry-run.sh
   ```
4. **Unmount and disconnect the virtual optical disk** before running any live Docker verification:
   ```bash
   cd ~
   sudo umount /mnt/viso
   ```
   Then detach/remove the virtual optical disk from the VM in VirtualBox before starting `bash docker/vm/mesh-vm.sh check`.

---

## 9. Reusable Dependency & Artifact Caching (`src/mesh/runner/cache.py`)

When `SandboxConfig.cache_dir` is set, `SandboxConfig.cache_enabled=True` (default), and `install_plan.strategy != "none"` or `artifacts` is non-empty, `run_in_sandbox` reuses immutable host-side archives across attempts and jobs while keeping every container isolated.

### Design & Security Model
1. **No host bind mounts, no shared writable volumes**: `validate_container_config` still rejects all bind mounts and host paths. Each run still allocates fresh per-run named Docker volumes (`mesh-repo-<run_id>`, `mesh-cache-<run_id>`, `mesh-output-<run_id>`) and deletes them in `finally`.
2. **No host code execution**: Cache key computation inspects only static manifest files (`requirements*.txt`, `pyproject.toml`, `setup.py`, `setup.cfg`, `environment.yml`/`.yaml`, `uv.lock`, `poetry.lock`, `Pipfile*`, `conda-lock.yml`), static tree digests, `InstallPlan` metadata, and declared artifacts. Repository code is never imported or executed on the host.
3. **Never extracted on host (bounded streaming)**: Phase A streams `/opt/venv` and `/cache` tar archives via Docker `get_archive` through bounded `SpooledTemporaryFile` buffers (`4 MiB` in-memory cap before spilling to unlinked OS temp files) and 64 KiB streaming validation/gzip compression (`0o444` files `venv.tar.gz`, `cache.tar.gz`, and `meta.json`). Cache hits stream-verify SHA-256 checksums into bounded spools, restore into a **stopped**, network-disabled (`network_mode="none"`, `cap_drop=["ALL"]`, `no-new-privileges:true`, `10001:10001`) `mesh-cache-restore-<run_id>` container via `put_archive`, commit an ephemeral `mesh-phase-b-<run_id>:latest` image, and immediately delete the restore container before running Phase B.
4. **Key binding (anti-poisoning & cross-project isolation)**: Keys are SHA-256 hashes of canonical JSON over `cache_schema_version`, `repo_source`, `repo_revision` (pinned commit SHA from `SandboxClaimRunner`, or deterministic static tree digest when run standalone), sorted dependency file hashes, `InstallPlan` fields, `python_version`, `platform_tag` (image OS/arch), `base_image`, `base_image_digest`, declared `artifacts`, and `allowlist_hosts`.
5. **Integrity, invalidation & bounded LRU storage**:
   - Every lookup re-verifies compressed/uncompressed archive SHA-256s, canonical input equality, safe tar member headers (rejecting `..`, leading `/`, devices/FIFOs, hardlinks, setuid/setgid, `/cache` symlinks, and escaping `/opt/venv` symlinks), and per-artifact manifest digests.
   - Corrupted or incomplete entries are quarantined/removed and fall back cleanly to live Phase A (with `cache_volume` reset cleanly; transient Docker errors fall back without deleting valid cache entries).
   - `staging/.tmp-*` directories hold per-staging advisory locks and are invisible until atomic `os.replace` under weakref-tracked intra-process locks + POSIX `fcntl.flock` locks.
   - `cache_max_bytes` (default 2 GiB, must be `> 0`) and `cache_max_entries` (default 32, must be `> 0`) are validated in `build_sandbox_plan()` and enforce LRU eviction via `DependencyCache.prune()`.
6. **Uncached execution preserved**: Passing `cache_dir=None` or `cache_enabled=False` runs the exact uncached two-phase path without creating host cache directories. *(Note for Member C: `RunConfig.cache_dir` defaults to `.mesh-cache`, which is not yet listed in root `.gitignore`.)*

### Security Assumptions
- Host OS/filesystem under `cache_dir` is trusted by the Stage 2 runner operator (files are stored `0o444`, and any tampering is detected via SHA-256 before container restore).
- `SandboxClaimRunner` passes trusted `repo.url` and checked-out `commit_sha`; standalone callers omitting `repo_revision` fall back to static tree hashing so distinct repos cannot collide.
- Egress proxy allowlisting guarantees Phase A dependency resolution cannot pull from arbitrary unvetted hosts while populating cache entries.

---

## 10. `[VM / NETWORK OPT-IN]` Live Phase A Allowlisted-Proxy Integration Test

To verify live PyPI installation through `mesh/egress-proxy` (`tests/stage2/test_phase_a_proxy_docker.py`) against the deterministic pure-Python fixture `fixtures/repos/toy_phase_a_proxy/` (`typing-extensions==4.12.2`):

```bash
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
MESH_ALLOW_LIVE_PROXY_TESTS=1 MESH_REQUIRE_DOCKER=1 \
  uv run pytest -m network tests/stage2/test_phase_a_proxy_docker.py -v
```

This opt-in `@pytest.mark.network` test is deselected by default `uv run pytest -q` (`not docker and not network`) and kept separate from the 14 offline-network `-m docker` VM suite in `docker/vm/mesh-vm.sh`. When executed in an isolated VM with internet access, it verifies:
1. Live uncached `typing-extensions==4.12.2` installation in Phase A through Squid `mesh-proxy-*`.
2. Availability of `typing_extensions` inside `/opt/venv` during offline Phase B (`PHASE_B_NETWORK_BLOCKED=1`).
3. Full `SandboxClaimRunner` verdict (`MATCH_WITHIN_TOLERANCE / IN_BAND`, `packages["typing-extensions"] == "4.12.2"`).
4. Immutable cache hit on subsequent run (`cache_hit=True`, `phase_a_wall_time_seconds == 0.0`) with zero leftover Docker containers, volumes, networks, or committed images.

---

## 11. `CSV_CELL` Parser Audit & Assumptions Requiring Member A Confirmation

`src/mesh/judge/parsers.py` implements `extract_csv_cell`, `_parse_csv_pattern`, and `parse_output_spec` (`OutputKind.CSV_CELL`):
- `_parse_csv_pattern` accepts:
  1. JSON object string (`{"row": <int>, "column": <int|str>, "delimiter": "<char>", "has_header": <bool>}`), rejecting boolean values (`true`/`false`) for `row`/`column` and non-boolean `has_header` strings.
  2. `<row>:<column>` (comma-delimited, `has_header=True`).
  3. `<column>` (row `0`, comma-delimited, `has_header=True`).
- **Status**: `src/mesh/extractor/`, `src/mesh/ingest/`, and `tests/stage1/` are currently empty stubs, and all `fixtures/` claims use `OutputKind.REGEX`.
- **Assumptions requiring Member A confirmation**:
  1. **Pattern schema**: Confirm whether Stage 1 emits `<row>:<column>`, JSON strings, or another convention when generating `OutputSpec(kind="csv_cell", pattern=...)`.
  2. **Stream vs file source**: `OutputSpec` in frozen contracts v0.1 has only `kind` and `pattern` (no file path), so `SandboxClaimRunner` parses CSV text from container `stdout` (fallback `stderr`). If Stage 1 expects reading an output CSV file from `/repo` or `/output`, either `entry.argv` must print the CSV or an RFC contract extension (Members A + B + C) is required.
  3. **Colons in header names**: Column names containing `:` must use the JSON object pattern form to avoid ambiguity with `<row>:<column>`.

---

## 12. Benchmark Mutations & Five-Repository Pilot Verification Plan

### All 8 Mutation Scenarios (`benchmark/mutations/config.yaml`)
Verified deterministically offline against `BenchmarkCase` + `contracts/schema/benchmark_case.schema.json`:
1. `mut_01_untouched_control` (`valid_control`, `mutation: null`) -> `MATCH_WITHIN_TOLERANCE / IN_BAND`
2. `mut_02_table_within_tolerance` (`delta_reported: +0.002`) -> `MATCH_WITHIN_TOLERANCE / IN_BAND`
3. `mut_03_table_beyond_tolerance` (`delta_reported: +0.050`) -> `MISMATCH / OUTSIDE_BAND`
4. `mut_04_dep_pin_removed` (`removed_package: typing-extensions`, missing import injected) -> `BUILD_FAILED / IMPORT_ERROR`
5. `mut_05_flag_renamed` (`--seed` -> `--random-seed` in `eval.py`) -> `BUILD_FAILED / MISSING_FLAG`
6. `mut_06_seed_or_split_changed` (noise `0.205` -> `0.450`, seed `+ 999`) -> `MISMATCH / OUTSIDE_BAND`
7. `mut_07_private_dataset_stub` (`private://...` artifact + marker) -> `UNVERIFIABLE_NO_ARTIFACTS / PRIVATE_DATA`
8. `mut_08_exceed_time_cap` (`timeout_s: 5`, sleep `120s`) -> `UNVERIFIABLE_NO_ARTIFACTS / TIMEOUT`

### Testing Mutations Against Real Pilot Repositories (Isolated VM Only)
Because `benchmark/mutations/run_all.py` targets `toy_honest` and `fixtures/claims.json` by default, apply equivalent controlled mutations against a local bare/cloned copy of a real pilot repository via a custom config YAML:
1. Clone the pinned public pilot repo cleanly inside the VM (`git clone <url> /tmp/pilot-src/<name> && git -C /tmp/pilot-src/<name> checkout <pinned_sha>`). Note: commit mutated repo trees on a temporary local branch inside `/tmp/pilot-mutated-repos/<case_id>` so `checkout_repo(..., allow_local=True)` can verify a 40-char commit SHA.
2. Create `/tmp/pilot-mutations.yaml` modeled on `benchmark/mutations/config.yaml`, pointing `base_repo` and `base_claim` to your pilot repo copy and verified pilot `Claim` JSON (note: for custom scripts whose noise/seed structure differs from `toy_honest`, adjust `mutate_seed_split` / `mutate_table_number` / `mutate_flag_rename` / `mutate_dependency_pin` overrides to match the pilot entrypoint).
3. Generate mutated cases:
   ```bash
   uv run python benchmark/mutations/run_all.py \
     --config /tmp/pilot-mutations.yaml \
     --cases-dir /tmp/pilot-mutated-cases \
     --repos-dir /tmp/pilot-mutated-repos
   ```
4. Commit each generated `/tmp/pilot-mutated-repos/<case_id>` tree as a local git repo and execute `SandboxClaimRunner` (configured with `configure_job(repo=RepoRef(...), job_id=..., runs_root=...)` until Member C wires `configure_job` into `mesh.eval.harness`), then inspect `verdict`, `reason_code`, `delta`, `traceback`, and Docker cleanup.

### Five-Repository Pilot Verification Plan (Pending Real-Repo Execution in VM)
Select 5 small/medium CPU-feasible public arXiv ML/CS repositories (no GPU-only workloads) covering distinct Stage 2 paths:
1. **Repo 1 (`requirements.txt`, regex output, fixed seed, `deterministic=true`)**: Verify uncached vs cached Phase A proxy install, `MATCH_WITHIN_TOLERANCE`, `n_runs=1`, and `pip_freeze` recording.
2. **Repo 2 (`pyproject.toml`, `n_runs>=3`, `deterministic=false`)**: Verify PEP 621/Poetry `pyproject.toml` detection, Attempt 0 cache population + Attempts 1–2 cache hits, multi-run aggregation (`measured_runs`, `delta`).
3. **Repo 3 (`setup.py` + `jsonpath` or `csv_cell` metric output)**: Verify AST-only static inspection (no host execution), Phase A package build in container, and structured output parsing.
4. **Repo 4 (external Hugging Face / GitHub release asset artifact + SHA-256 check)**: Verify Phase A allowlisted artifact prefetch, `/cache/.manifest.json` integrity, `/cache` read-only mount in Phase B (`HF_HUB_OFFLINE=1`), and cache reuse.
5. **Repo 5 (controlled failure / timeout / mutated pair)**: Apply the 8 seeded mutations on 1 pilot repo (`control`, `table_within`, `table_beyond`, `dep_pin_removed`, `flag_renamed`, `seed_split`, `private_dataset`, `timeout`) to verify end-to-end confusion matrix, traceback preservation, and zero Docker resource leaks.

**Pilot exit criteria**: All 5 pilot runs + 8 mutated pilot checks complete cleanly in the isolated VM, zero `mesh.job_id` or `mesh-phase-b-*` Docker leftovers remain, Phase A proxy works for all declared dependencies, and host `cache_dir` shows measurable cache hits on repeat attempts without cross-project contamination.

---

## 13. Stage 2 Ownership & Attribution References

- **Primary Contributor (Stage 2)**: [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) · [arnabbyte/mesh-b](https://github.com/arnabbyte/mesh-b) — Role: Member B (`Sandbox Runner and Deterministic Judge Lead`).
- **Scope**: `src/mesh/runner/`, `src/mesh/judge/`, `docker/`, `tests/stage2/`, `tests/security/`, `benchmark/mutations/`, and `fixtures/repos/`.
- **Full File Inventory & Design Record**: [docs/contributions/arnab-patra.md](contributions/arnab-patra.md) · [docs/verification/stage2-member-b.md](verification/stage2-member-b.md).
- **Files Excluded from Inline Comments**: `docker/egress-proxy/allowlist.txt` and `docker/egress-proxy/squid.conf` (to preserve live-verified checksums and exact Squid ACL inputs), fixture manifests (`toy_honest/requirements.txt`, `toy_phase_a_proxy/requirements.txt`, `toy_pyproject/pyproject.toml`), `src/mesh/*/py.typed` PEP 561 markers, and `.gitkeep` placeholders.
