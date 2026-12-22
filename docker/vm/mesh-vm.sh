#!/usr/bin/env bash
# Stage 2 · Docker verification automation · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b
# Supervised VirtualBox VM automation for Mesh Stage 2 real-Docker verification.
# Supports: check | setup | build | smoke | test | report | help

set -u
set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd -P)"

DEFAULT_BUILD_TIMEOUT_SECONDS=900
DEFAULT_TEST_TIMEOUT_SECONDS=180
DEFAULT_HEARTBEAT_INTERVAL_SECONDS=5
KERNEL_SNAPSHOT_MAX_AGE_SECONDS=1800
MIN_RAM_FAIL_MIB=768
MIN_RAM_WARN_MIB=1024
MIN_DISK_BUILD_MIB=4096
MIN_DISK_TEST_MIB=2048

SMOKE_NODE_ID="tests/stage2/test_sandbox_docker.py::test_docker_toy_noreqs_sandbox_smoke"

EXPECTED_IMAGES=(
  "mesh/sandbox-py310:latest|docker/Dockerfile.py310|docker"
  "mesh/sandbox-py311:latest|docker/Dockerfile.py311|docker"
  "mesh/sandbox-py312:latest|docker/Dockerfile.py312|docker"
  "mesh/egress-proxy:latest|docker/egress-proxy/Dockerfile|docker/egress-proxy"
)

EXPECTED_DOCKER_TESTS=(
  "tests/stage2/test_sandbox_docker.py::test_docker_toy_noreqs_sandbox_smoke"
  "tests/stage2/test_sandbox_docker.py::test_docker_attach_immediate_exit_captures_output"
  "tests/stage2/test_sandbox_docker.py::test_docker_attach_separates_stdout_and_stderr"
  "tests/stage2/test_sandbox_docker.py::test_docker_attach_captures_early_and_late_output"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_phase_b_blocks_internet"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_blocks_host_file_read"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_enforces_pids_limit"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_enforces_timeout"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_enforces_stdout_output_limit"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_enforces_read_only_rootfs"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_hides_docker_socket"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_enforces_memory_limit_oom"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_missing_flag_verdict"
  "tests/security/test_sandbox_redteam_docker.py::test_docker_private_dataset_verdict"
)

REQUIRED_PROJECT_FILES=(
  "pyproject.toml"
  "uv.lock"
  ".python-version"
  "docker/Dockerfile.py310"
  "docker/Dockerfile.py311"
  "docker/Dockerfile.py312"
  "docker/egress-proxy/Dockerfile"
  "docker/egress-proxy/squid.conf"
  "docker/egress-proxy/allowlist.txt"
  "src/mesh/runner/sandbox.py"
  "src/mesh/runner/claim_runner.py"
  "tests/stage2/conftest.py"
  "tests/security/conftest.py"
  "tests/stage2/test_sandbox_docker.py"
  "tests/security/test_sandbox_redteam_docker.py"
)

REPORTS_BASE="${HOME}/mesh-reports"
KERNEL_SNAPSHOT_PATH="${HOME}/kernel-now.log"

ACTIVE_HEARTBEAT_PID=""
ACTIVE_RUN_DIR=""

# ---------------------------------------------------------------------------
# Basic logging, redaction, and cleanup traps
# ---------------------------------------------------------------------------

log_info() {
  printf '[INFO] %s\n' "$*"
}

log_status() {
  local label="$1"
  local status="$2"
  shift 2
  if [[ $# -gt 0 ]]; then
    printf '[%s] %s: %s\n' "$status" "$label" "$*"
  else
    printf '[%s] %s\n' "$status" "$label"
  fi
}

log_dry() {
  printf '[DRY RUN] %s\n' "$*"
}

redact_text() {
  local text="$1"
  printf '%s' "$text" | sed -E \
    -e 's#([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@[:space:]]+@#\1***@#g' \
    -e 's#([Tt][Oo][Kk][Ee][Nn]|[Pp][Aa][Ss][Ss][Ww][Oo][Rr][Dd]|[Pp][Aa][Ss][Ss][Ww][Dd]|[Ss][Ee][Cc][Rr][Ee][Tt]|[Aa][Pp][Ii]_[Kk][Ee][Yy])=[^[:space:]&;]+#\1=<redacted>#g'
}

utc_now() {
  date -u +"%Y-%m-%dT%H:%M:%SZ"
}

epoch_now() {
  date -u +%s
}

is_dry_run() {
  [[ "${MESH_VM_DRY_RUN:-}" == "1" ]]
}

is_unknown_kernel_accepted() {
  [[ "${MESH_VM_ACCEPT_UNKNOWN_KERNEL:-}" == "1" ]]
}

validate_positive_int() {
  local name="$1"
  local val="$2"
  if [[ ! "$val" =~ ^[0-9]+$ ]] || [[ "$val" -le 0 ]]; then
    printf '[FAIL] %s must be a positive integer, got: %s\n' "$name" "$val" >&2
    return 1
  fi
  return 0
}

resolve_timeouts() {
  BUILD_TIMEOUT_SECONDS="${MESH_VM_BUILD_TIMEOUT_SECONDS-$DEFAULT_BUILD_TIMEOUT_SECONDS}"
  TEST_TIMEOUT_SECONDS="${MESH_VM_TEST_TIMEOUT_SECONDS-$DEFAULT_TEST_TIMEOUT_SECONDS}"
  validate_positive_int "MESH_VM_BUILD_TIMEOUT_SECONDS" "$BUILD_TIMEOUT_SECONDS" || return 1
  validate_positive_int "MESH_VM_TEST_TIMEOUT_SECONDS" "$TEST_TIMEOUT_SECONDS" || return 1
  return 0
}

stop_heartbeat() {
  if [[ -n "${ACTIVE_HEARTBEAT_PID:-}" ]]; then
    kill "$ACTIVE_HEARTBEAT_PID" 2>/dev/null || true
    wait "$ACTIVE_HEARTBEAT_PID" 2>/dev/null || true
    ACTIVE_HEARTBEAT_PID=""
  fi
}

cleanup_on_exit() {
  stop_heartbeat
}

trap cleanup_on_exit EXIT INT TERM

start_heartbeat() {
  local hb_file="$1"
  local label="$2"
  if is_dry_run; then
    return 0
  fi
  stop_heartbeat
  : > "$hb_file"
  (
    HB_SLEEP_PID=""
    trap 'if [[ -n "${HB_SLEEP_PID:-}" ]]; then kill "$HB_SLEEP_PID" 2>/dev/null || true; wait "$HB_SLEEP_PID" 2>/dev/null || true; fi; exit 0' TERM INT
    while true; do
      local up_s="unknown"
      if [[ -r /proc/uptime ]]; then
        up_s="$(awk '{print $1}' /proc/uptime 2>/dev/null || printf 'unknown')"
      fi
      printf '%s\t%s\t%s\t%s\n' "$(utc_now)" "$(epoch_now)" "$up_s" "$label" >> "$hb_file"
      sleep "$DEFAULT_HEARTBEAT_INTERVAL_SECONDS" &
      HB_SLEEP_PID="$!"
      wait "$HB_SLEEP_PID" 2>/dev/null || true
      HB_SLEEP_PID=""
    done
  ) &
  ACTIVE_HEARTBEAT_PID="$!"
}

summarize_heartbeat() {
  local hb_file="$1"
  local label="$2"
  if [[ ! -f "$hb_file" ]]; then
    printf '%s: expected=%ss max_gap=N/A status=INSUFFICIENT_DATA (no heartbeat file)\n' \
      "$label" "$DEFAULT_HEARTBEAT_INTERVAL_SECONDS"
    return 0
  fi
  local line_count
  line_count="$(wc -l < "$hb_file" | tr -d '[:space:]')"
  if [[ -z "$line_count" ]] || [[ "$line_count" -lt 2 ]]; then
    printf '%s: expected=%ss samples=%s max_gap=N/A status=INSUFFICIENT_DATA (fewer than 2 samples)\n' \
      "$label" "$DEFAULT_HEARTBEAT_INTERVAL_SECONDS" "${line_count:-0}"
    return 0
  fi
  local max_gap
  max_gap="$(awk -F'\t' '
    NR == 1 { prev = $2; max = 0; next }
    {
      gap = $2 - prev;
      if (gap > max) max = gap;
      prev = $2;
    }
    END { printf "%d", max }
  ' "$hb_file")"
  local anomaly="OK"
  if [[ "$max_gap" -gt $((DEFAULT_HEARTBEAT_INTERVAL_SECONDS * 3)) ]]; then
    anomaly="WARN (gap ${max_gap}s > $((DEFAULT_HEARTBEAT_INTERVAL_SECONDS * 3))s; suggests possible stall, not proof)"
  fi
  printf '%s: expected=%ss samples=%s max_gap=%ss status=%s\n' \
    "$label" "$DEFAULT_HEARTBEAT_INTERVAL_SECONDS" "$line_count" "$max_gap" "$anomaly"
}

# ---------------------------------------------------------------------------
# Environment, WSL, Boot ID, Uptime, and Resource helpers
# ---------------------------------------------------------------------------

detect_wsl() {
  if [[ -n "${WSL_DISTRO_NAME:-}" ]] || [[ -n "${WSL_INTEROP:-}" ]]; then
    return 0
  fi
  if [[ -r /proc/sys/kernel/osrelease ]] && grep -qiE 'microsoft|wsl' /proc/sys/kernel/osrelease 2>/dev/null; then
    return 0
  fi
  if [[ -r /proc/version ]] && grep -qiE 'microsoft|wsl' /proc/version 2>/dev/null; then
    return 0
  fi
  return 1
}

require_not_wsl() {
  local stage_name="$1"
  if detect_wsl; then
    log_status "WSL Guard" "FAIL" "WSL environment detected while running live stage '${stage_name}'."
    printf 'Real Docker execution and VM checks belong inside the isolated VirtualBox Ubuntu VM.\n' >&2
    printf 'To preview planned commands safely inside WSL, run:\n' >&2
    printf '  MESH_VM_DRY_RUN=1 bash docker/vm/mesh-vm.sh %s\n' "$stage_name" >&2
    return 1
  fi
  return 0
}

require_non_root() {
  if [[ "$(id -u)" -eq 0 ]]; then
    log_status "User Check" "FAIL" "Do not run this script as root or with sudo."
    printf 'Run as your normal non-root VM user (e.g. meshuser).\n' >&2
    return 1
  fi
  return 0
}

read_boot_id() {
  if [[ -r /proc/sys/kernel/random/boot_id ]]; then
    tr -d '[:space:]' < /proc/sys/kernel/random/boot_id
  else
    printf 'unavailable'
  fi
}

read_uptime_seconds() {
  if [[ -r /proc/uptime ]]; then
    awk '{print $1}' /proc/uptime
  else
    printf '0'
  fi
}

read_uptime_int() {
  local raw
  raw="$(read_uptime_seconds)"
  printf '%s' "${raw%%.*}"
}

format_uptime_human() {
  local secs
  secs="$(read_uptime_int)"
  if [[ ! "$secs" =~ ^[0-9]+$ ]]; then
    printf 'unknown'
    return 0
  fi
  local days=$((secs / 86400))
  local hours=$(((secs % 86400) / 3600))
  local mins=$(((secs % 3600) / 60))
  local rem=$((secs % 60))
  if [[ "$days" -gt 0 ]]; then
    printf '%dd %dh %dm %ds (%ss)' "$days" "$hours" "$mins" "$rem" "$secs"
  else
    printf '%dh %dm %ds (%ss)' "$hours" "$mins" "$rem" "$secs"
  fi
}

read_os_pretty() {
  if [[ -r /etc/os-release ]]; then
    local name=""
    name="$(awk -F= '/^PRETTY_NAME=/{gsub(/^"|"$/, "", $2); print $2; exit}' /etc/os-release)"
    if [[ -n "$name" ]]; then
      printf '%s' "$name"
      return 0
    fi
  fi
  uname -o 2>/dev/null || printf 'Linux'
}

read_mem_available_mib() {
  if [[ -r /proc/meminfo ]]; then
    awk '/^MemAvailable:/ {printf "%d", int($2 / 1024); exit}' /proc/meminfo
  else
    printf '0'
  fi
}

read_mem_total_mib() {
  if [[ -r /proc/meminfo ]]; then
    awk '/^MemTotal:/ {printf "%d", int($2 / 1024); exit}' /proc/meminfo
  else
    printf '0'
  fi
}

read_swap_info() {
  if [[ -r /proc/meminfo ]]; then
    awk '
      /^SwapTotal:/ { total = int($2 / 1024) }
      /^SwapFree:/  { free  = int($2 / 1024) }
      END { printf "total=%dMiB free=%dMiB", total, free }
    ' /proc/meminfo
  else
    printf 'unavailable'
  fi
}

read_disk_free_mib() {
  local target_path="$1"
  if [[ -e "$target_path" ]]; then
    df -Pm "$target_path" 2>/dev/null | awk 'NR==2 {print $4}'
  else
    printf ''
  fi
}

check_memory_threshold() {
  local avail_mib
  avail_mib="$(read_mem_available_mib)"
  local total_mib
  total_mib="$(read_mem_total_mib)"
  if [[ ! "$avail_mib" =~ ^[0-9]+$ ]] || [[ "$avail_mib" -lt "$MIN_RAM_FAIL_MIB" ]]; then
    log_status "Memory (MemAvailable)" "FAIL" \
      "${avail_mib} MiB available of ${total_mib} MiB total (minimum required: ${MIN_RAM_FAIL_MIB} MiB)"
    return 1
  elif [[ "$avail_mib" -lt "$MIN_RAM_WARN_MIB" ]]; then
    log_status "Memory (MemAvailable)" "WARN" \
      "${avail_mib} MiB available of ${total_mib} MiB total (warn below ${MIN_RAM_WARN_MIB} MiB; swap: $(read_swap_info))"
    return 0
  else
    log_status "Memory (MemAvailable)" "PASS" \
      "${avail_mib} MiB available of ${total_mib} MiB total (swap: $(read_swap_info))"
    return 0
  fi
}

check_disk_threshold() {
  local path="$1"
  local label="$2"
  local min_mib="$3"
  local free_mib
  free_mib="$(read_disk_free_mib "$path")"
  if [[ -z "$free_mib" ]] || [[ ! "$free_mib" =~ ^[0-9]+$ ]]; then
    log_status "Disk (${label})" "UNKNOWN" "Could not determine free disk space at ${path}"
    return 2
  fi
  local free_gib
  free_gib="$(awk -v m="$free_mib" 'BEGIN {printf "%.2f", m / 1024}')"
  if [[ "$free_mib" -lt "$min_mib" ]]; then
    log_status "Disk (${label})" "FAIL" \
      "${free_gib} GiB (${free_mib} MiB) free at ${path}; minimum required is ${min_mib} MiB"
    return 1
  fi
  log_status "Disk (${label})" "PASS" "${free_gib} GiB (${free_mib} MiB) free at ${path}"
  return 0
}

# ---------------------------------------------------------------------------
# Project file, uv, Python, and Rootless Docker checks
# ---------------------------------------------------------------------------

check_project_files() {
  local missing=0
  local rel
  for rel in "${REQUIRED_PROJECT_FILES[@]}"; do
    if [[ ! -f "${REPO_ROOT}/${rel}" ]]; then
      log_status "Project file" "FAIL" "Missing required file: ${rel}"
      missing=$((missing + 1))
    fi
  done
  if [[ "$missing" -gt 0 ]]; then
    return 1
  fi
  log_status "Project files" "PASS" "All ${#REQUIRED_PROJECT_FILES[@]} required repository files present under ${REPO_ROOT}"
  return 0
}

UV_BIN=""
PYTHON_311_BIN=""
VENV_PYTHON=""

locate_uv() {
  UV_BIN=""
  if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
  elif [[ -x "${HOME}/.uv-tools/bin/uv" ]]; then
    UV_BIN="${HOME}/.uv-tools/bin/uv"
  elif [[ -x "${HOME}/.local/bin/uv" ]]; then
    UV_BIN="${HOME}/.local/bin/uv"
  fi
  if [[ -z "$UV_BIN" ]]; then
    return 1
  fi
  return 0
}

check_python_and_uv() {
  local allow_missing_venv="${1:-1}"
  if ! locate_uv; then
    log_status "uv executable" "FAIL" "uv not found in PATH, ${HOME}/.uv-tools/bin/uv, or ${HOME}/.local/bin/uv"
    return 1
  fi
  local uv_ver
  uv_ver="$("$UV_BIN" --version 2>&1 || true)"
  log_status "uv executable" "PASS" "${UV_BIN} (${uv_ver})"

  PYTHON_311_BIN="$(UV_PYTHON_DOWNLOADS=never "$UV_BIN" python find 3.11 2>/dev/null || true)"
  if [[ -z "$PYTHON_311_BIN" ]] || [[ ! -x "$PYTHON_311_BIN" ]]; then
    log_status "Python 3.11" "FAIL" "Python 3.11 not found via '${UV_BIN} python find 3.11' (automatic downloads disabled)"
    return 1
  fi
  local py311_ver
  py311_ver="$("$PYTHON_311_BIN" --version 2>&1 || true)"
  if [[ ! "$py311_ver" =~ ^Python\ 3\.11\. ]]; then
    log_status "Python 3.11" "FAIL" "Expected Python 3.11.x, found: ${py311_ver}"
    return 1
  fi
  log_status "Python 3.11" "PASS" "${py311_ver} at ${PYTHON_311_BIN}"

  VENV_PYTHON="${REPO_ROOT}/.venv/bin/python"
  if [[ ! -x "$VENV_PYTHON" ]]; then
    if [[ "$allow_missing_venv" -eq 1 ]]; then
      log_status "Project venv" "WARN" "SETUP REQUIRED: ${VENV_PYTHON} not present yet (run: bash docker/vm/mesh-vm.sh setup)"
      log_status "Docker Python SDK" "NOT RUN" "Project venv missing; run setup first"
      return 2
    fi
    log_status "Project venv" "FAIL" "Missing ${VENV_PYTHON}; run: bash docker/vm/mesh-vm.sh setup"
    return 1
  fi

  local venv_ver
  venv_ver="$("$VENV_PYTHON" --version 2>&1 || true)"
  if [[ ! "$venv_ver" =~ ^Python\ 3\.11\. ]]; then
    log_status "Project venv" "FAIL" "Expected Python 3.11 in .venv, got: ${venv_ver}"
    return 1
  fi
  log_status "Project venv" "PASS" "${venv_ver} at ${VENV_PYTHON}"

  local sdk_ver=""
  if sdk_ver="$("$VENV_PYTHON" -c "import docker; print(docker.__version__)" 2>/dev/null)"; then
    log_status "Docker Python SDK" "PASS" "docker ${sdk_ver} importable in .venv"
  else
    if [[ "$allow_missing_venv" -eq 1 ]]; then
      log_status "Docker Python SDK" "WARN" "SETUP REQUIRED: 'docker' package not installed in .venv (run: bash docker/vm/mesh-vm.sh setup)"
      return 2
    fi
    log_status "Docker Python SDK" "FAIL" "'docker' package unavailable in .venv; run: bash docker/vm/mesh-vm.sh setup"
    return 1
  fi
  return 0
}

ROOTLESS_SOCKET_PATH=""
RESOLVED_DOCKER_HOST=""
DOCKER_ROOT_DIR=""

resolve_rootless_docker_endpoint() {
  local uid_now
  uid_now="$(id -u)"
  local runtime_dir="${XDG_RUNTIME_DIR:-}"
  if [[ -z "$runtime_dir" ]]; then
    runtime_dir="/run/user/${uid_now}"
    log_status "XDG_RUNTIME_DIR" "WARN" "XDG_RUNTIME_DIR is unset; inspecting ${runtime_dir} for UID ${uid_now}"
  fi
  ROOTLESS_SOCKET_PATH="${runtime_dir}/docker.sock"

  if [[ ! -e "$ROOTLESS_SOCKET_PATH" ]]; then
    log_status "Rootless socket" "FAIL" "Expected rootless socket missing: ${ROOTLESS_SOCKET_PATH}"
    printf 'Hint: inside the VM check: systemctl --user status docker --no-pager\n' >&2
    return 1
  fi
  if [[ ! -S "$ROOTLESS_SOCKET_PATH" ]]; then
    log_status "Rootless socket" "FAIL" "Path exists but is not a Unix socket: ${ROOTLESS_SOCKET_PATH}"
    return 1
  fi
  if [[ ! -O "$ROOTLESS_SOCKET_PATH" ]]; then
    log_status "Rootless socket" "FAIL" "Socket ${ROOTLESS_SOCKET_PATH} is not owned by current user ($(id -un))"
    return 1
  fi

  local expected_host="unix://${ROOTLESS_SOCKET_PATH}"
  if [[ -n "${DOCKER_HOST:-}" ]] && [[ "${DOCKER_HOST}" != "$expected_host" ]]; then
    log_status "DOCKER_HOST" "FAIL" \
      "Conflicting DOCKER_HOST=$(redact_text "${DOCKER_HOST}") (expected ${expected_host}; refusing remote or rootful socket)"
    return 1
  fi
  if [[ -n "${DOCKER_CONTEXT:-}" ]] && [[ "${DOCKER_CONTEXT}" != "rootless" ]]; then
    log_status "DOCKER_CONTEXT" "FAIL" \
      "Conflicting DOCKER_CONTEXT=${DOCKER_CONTEXT} (expected 'rootless' or unset with rootless DOCKER_HOST)"
    return 1
  fi

  RESOLVED_DOCKER_HOST="$expected_host"
  export DOCKER_HOST="$RESOLVED_DOCKER_HOST"
  log_status "Rootless endpoint" "PASS" "${RESOLVED_DOCKER_HOST}"
  return 0
}

verify_docker_daemon_and_cgroups() {
  local sdk_ready="${1:-0}"

  if ! command -v docker >/dev/null 2>&1; then
    log_status "Docker CLI" "FAIL" "docker CLI not found in PATH"
    return 1
  fi
  if ! resolve_rootless_docker_endpoint; then
    return 1
  fi

  local active_ctx="unknown"
  active_ctx="$(docker context show 2>/dev/null || printf 'unknown')"
  if [[ "$active_ctx" != "rootless" ]]; then
    log_status "Docker CLI context" "WARN" \
      "Active context is '${active_ctx}' (DOCKER_HOST=${RESOLVED_DOCKER_HOST} pins rootless endpoint for this run)"
  else
    log_status "Docker CLI context" "PASS" "rootless"
  fi

  local cli_ver srv_ver
  cli_ver="$(docker version --format '{{.Client.Version}}' 2>/dev/null || true)"
  srv_ver="$(docker version --format '{{.Server.Version}}' 2>/dev/null || true)"
  if [[ -z "$srv_ver" ]]; then
    log_status "Docker daemon" "FAIL" "Rootless Docker daemon unreachable at ${RESOLVED_DOCKER_HOST}"
    printf 'Hint: inside the VM run: systemctl --user status docker --no-pager\n' >&2
    return 1
  fi
  log_status "Docker versions" "PASS" "client=${cli_ver:-unknown} server=${srv_ver}"

  local info_line
  info_line="$(docker info --format '{{.SecurityOptions}}|{{.CgroupDriver}}|{{.CgroupVersion}}|{{.DockerRootDir}}' 2>/dev/null || true)"
  if [[ -z "$info_line" ]]; then
    log_status "Docker info" "FAIL" "Failed to query docker info from ${RESOLVED_DOCKER_HOST}"
    return 1
  fi
  local sec_opts cgroup_drv cgroup_ver
  IFS='|' read -r sec_opts cgroup_drv cgroup_ver DOCKER_ROOT_DIR <<< "$info_line"

  if [[ "$sec_opts" != *"rootless"* ]]; then
    log_status "Rootless security" "FAIL" "Docker SecurityOptions lacks 'rootless': ${sec_opts}"
    return 1
  fi
  log_status "Rootless security" "PASS" "${sec_opts}"

  if [[ "$cgroup_ver" != "2" ]] || [[ "$cgroup_drv" != "systemd" ]]; then
    log_status "Docker cgroup config" "FAIL" \
      "Expected CgroupVersion=2 and CgroupDriver=systemd, got CgroupVersion=${cgroup_ver} CgroupDriver=${cgroup_drv}"
    return 1
  fi
  log_status "Docker cgroup config" "PASS" "CgroupVersion=${cgroup_ver} CgroupDriver=${cgroup_drv} (config check only; enforcement tested in VM)"

  if [[ ! -r /sys/fs/cgroup/cgroup.controllers ]]; then
    log_status "Kernel cgroup v2" "FAIL" "/sys/fs/cgroup/cgroup.controllers not readable"
    return 1
  fi
  local root_ctrls
  root_ctrls="$(cat /sys/fs/cgroup/cgroup.controllers 2>/dev/null || true)"
  local user_ctrls="$root_ctrls"
  if [[ -r /proc/self/cgroup ]]; then
    local cg_rel
    cg_rel="$(awk -F: '$1=="0"{print $3; exit}' /proc/self/cgroup 2>/dev/null || true)"
    if [[ -n "$cg_rel" ]] && [[ -r "/sys/fs/cgroup${cg_rel}/cgroup.controllers" ]]; then
      user_ctrls="$(cat "/sys/fs/cgroup${cg_rel}/cgroup.controllers" 2>/dev/null || true)"
    elif [[ -r "/sys/fs/cgroup/user.slice/user-$(id -u).slice/cgroup.controllers" ]]; then
      user_ctrls="$(cat "/sys/fs/cgroup/user.slice/user-$(id -u).slice/cgroup.controllers" 2>/dev/null || true)"
    fi
  fi
  local missing_ctrls=""
  local req_c
  for req_c in cpu memory pids; do
    if [[ " $user_ctrls " != *" $req_c "* ]]; then
      missing_ctrls="${missing_ctrls} ${req_c}"
    fi
  done
  if [[ -n "$missing_ctrls" ]]; then
    log_status "Delegated controllers" "FAIL" \
      "Missing delegated cgroup v2 controllers:${missing_ctrls} (found: ${user_ctrls:-none})"
    return 1
  fi
  log_status "Delegated controllers" "PASS" "cpu, memory, pids present (${user_ctrls})"

  if [[ "$sdk_ready" -eq 1 ]]; then
    local sdk_ping_out
    if sdk_ping_out="$("$VENV_PYTHON" -c "import docker; c = docker.from_env(timeout=5); ok = c.ping(); c.close(); raise SystemExit(0 if ok is True else 1)" 2>&1)"; then
      log_status "Docker SDK ping" "PASS" "docker.from_env().ping() == True via ${RESOLVED_DOCKER_HOST}"
    else
      log_status "Docker SDK ping" "FAIL" "$(redact_text "$sdk_ping_out")"
      return 1
    fi
  else
    log_status "Docker SDK ping" "NOT RUN" "Skipped until project .venv is synchronized via setup"
  fi
  return 0
}

# ---------------------------------------------------------------------------
# Kernel stability & manual snapshot verification (Sections 13A-13E)
# ---------------------------------------------------------------------------

KERNEL_STATUS="UNKNOWN"
KERNEL_SOURCE="unavailable"
KERNEL_SNAPSHOT_AGE_DESC="N/A"
KERNEL_WARNINGS_TEXT=""
KERNEL_STALL_SUMMARY=""
KERNEL_OVERRIDE_USED="no"

STALL_REGEX='watchdog: BUG: soft lockup|BUG: soft lockup|hard LOCKUP|rcu_preempt detected stalls|rcu_sched detected stalls|self-detected stall on CPU|detected expedited stalls|RCU.*starvation|kthread starvation|hung_task_timeout_secs|blocked for more than [0-9]+ seconds|clocksource.*unstable|hrtimer: interrupt took'
IO_ERR_REGEX='blk_update_request: I/O error|Buffer I/O error|EXT4-fs error|XFS .* error|nvme.*I/O tag.*abort'
HOST_OOM_REGEX='Out of memory: Killed process|oom-kill:constraint=CONSTRAINT_NONE|System is out of memory'
NON_STALL_WARN_REGEX='vmwgfx|Memory cgroup out of memory'

read_boot_epoch() {
  local btime=""
  if [[ -r /proc/stat ]]; then
    btime="$(awk '/^btime / {print $2; exit}' /proc/stat 2>/dev/null || true)"
  fi
  if [[ "$btime" =~ ^[0-9]+$ ]] && [[ "$btime" -gt 0 ]]; then
    printf '%s' "$btime"
    return 0
  fi
  local now_ep up_int
  now_ep="$(epoch_now)"
  up_int="$(read_uptime_int)"
  printf '%s' "$((now_ep - up_int))"
}

validate_kernel_snapshot_file() {
  local snap_path="$1"
  local min_mtime_epoch="${2:-0}"

  if [[ ! -e "$snap_path" ]]; then
    printf 'missing'
    return 1
  fi
  if [[ -L "$snap_path" ]]; then
    printf 'rejected: symbolic link not allowed (%s)' "$snap_path"
    return 1
  fi
  if [[ ! -f "$snap_path" ]]; then
    printf 'rejected: not a regular file (%s)' "$snap_path"
    return 1
  fi
  if [[ ! -O "$snap_path" ]]; then
    printf 'rejected: file not owned by current user (%s)' "$snap_path"
    return 1
  fi
  if [[ ! -r "$snap_path" ]]; then
    printf 'rejected: file not readable (%s)' "$snap_path"
    return 1
  fi
  if [[ ! -s "$snap_path" ]]; then
    printf 'rejected: empty snapshot file (%s)' "$snap_path"
    return 1
  fi
  if ! grep -qE '^\[[A-Za-z]{3} [A-Za-z]{3} [ 0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4}\]|^\[[[:space:]]*[0-9]+\.[0-9]+\]|Linux version ' "$snap_path" 2>/dev/null; then
    printf 'rejected: does not contain recognizable kernel log records (%s)' "$snap_path"
    return 1
  fi

  local now_ep boot_ep mtime_ep age_s
  now_ep="$(epoch_now)"
  boot_ep="$(read_boot_epoch)"
  mtime_ep="$(stat -c %Y "$snap_path" 2>/dev/null || printf '0')"

  if [[ "$mtime_ep" -gt "$now_ep" ]]; then
    printf 'rejected: snapshot mtime (%s) is in the future relative to current clock (%s)' "$mtime_ep" "$now_ep"
    return 1
  fi
  if [[ "$mtime_ep" -le "$boot_ep" ]]; then
    printf 'rejected: snapshot originates from a previous boot (mtime=%s <= boot=%s)' "$mtime_ep" "$boot_ep"
    return 1
  fi
  if [[ "$min_mtime_epoch" -gt 0 ]] && [[ "$mtime_ep" -le "$min_mtime_epoch" ]]; then
    printf 'stale: snapshot (mtime=%s) predates completion of previous heavy stage (%s)' "$mtime_ep" "$min_mtime_epoch"
    return 2
  fi
  age_s=$((now_ep - mtime_ep))
  if [[ "$age_s" -gt "$KERNEL_SNAPSHOT_MAX_AGE_SECONDS" ]]; then
    printf 'stale: snapshot is %ds old (max allowed %ds)' "$age_s" "$KERNEL_SNAPSHOT_MAX_AGE_SECONDS"
    return 2
  fi
  printf 'valid: captured %ds ago (static point-in-time snapshot; NOT continuous monitoring)' "$age_s"
  return 0
}

scan_kernel_text() {
  local log_content="$1"
  local stall_hits=""
  local io_hits=""
  local host_oom_hits=""
  local warn_hits=""

  stall_hits="$(printf '%s\n' "$log_content" | grep -iE "$STALL_REGEX" || true)"
  io_hits="$(printf '%s\n' "$log_content" | grep -iE "$IO_ERR_REGEX" || true)"
  host_oom_hits="$(printf '%s\n' "$log_content" | grep -viE 'Memory cgroup|cgroup out of memory' | grep -iE "$HOST_OOM_REGEX" || true)"
  warn_hits="$(printf '%s\n' "$log_content" | grep -iE "$NON_STALL_WARN_REGEX" || true)"

  KERNEL_WARNINGS_TEXT=""
  if [[ -n "$warn_hits" ]]; then
    KERNEL_WARNINGS_TEXT="$(printf '%s\n' "$warn_hits" | tail -n 20)"
  fi

  if [[ -n "$stall_hits" ]] || [[ -n "$io_hits" ]] || [[ -n "$host_oom_hits" ]]; then
    KERNEL_STATUS="FAIL"
    KERNEL_STALL_SUMMARY="$(printf '%s\n%s\n%s\n' "$stall_hits" "$io_hits" "$host_oom_hits" | sed '/^$/d' | tail -n 10)"
    return 1
  fi

  KERNEL_STATUS="PASS"
  KERNEL_STALL_SUMMARY=""
  return 0
}

LIVE_KERNEL_LOGS=""

read_unprivileged_live_kernel_logs() {
  LIVE_KERNEL_LOGS=""
  local out=""
  local rc=0
  if command -v journalctl >/dev/null 2>&1; then
    rc=0
    out="$(journalctl -k -b --no-pager 2>&1)" || rc=$?
    if [[ "$rc" -eq 0 ]] && [[ -n "$out" ]] && \
       ! printf '%s' "$out" | grep -qiE 'No journal files were found|Insufficient permissions|not seeing messages from other users|Failed to open|Permission denied|-- No entries --'; then
      if printf '%s\n' "$out" | grep -qE 'kernel:|Linux version|systemd|watchdog|dmesg|^[A-Za-z]{3} [ 0-9]{2} '; then
        KERNEL_SOURCE="live: journalctl -k -b --no-pager"
        LIVE_KERNEL_LOGS="$out"
        return 0
      fi
    fi
  fi

  if command -v dmesg >/dev/null 2>&1; then
    rc=0
    out="$(dmesg -T 2>&1)" || rc=$?
    if [[ "$rc" -ne 0 ]] && printf '%s' "$out" | grep -qiE 'invalid option|unrecognized option'; then
      rc=0
      out="$(dmesg 2>&1)" || rc=$?
    fi
    if [[ "$rc" -eq 0 ]] && [[ -n "$out" ]] && \
       ! printf '%s' "$out" | grep -qiE 'read kernel buffer failed|Operation not permitted|Permission denied'; then
      if printf '%s\n' "$out" | grep -qE '^\[|Linux version '; then
        KERNEL_SOURCE="live: dmesg"
        LIVE_KERNEL_LOGS="$out"
        return 0
      fi
    fi
  fi

  return 1
}

assess_kernel_health() {
  local min_snap_epoch="${1:-0}"
  local confirmed_prev_fail="${2:-0}"
  KERNEL_OVERRIDE_USED="no"
  KERNEL_SNAPSHOT_AGE_DESC="N/A"
  KERNEL_WARNINGS_TEXT=""
  KERNEL_STALL_SUMMARY=""

  if [[ "$confirmed_prev_fail" -eq 1 ]]; then
    KERNEL_STATUS="FAIL"
    KERNEL_SOURCE="persisted current-boot failure"
    KERNEL_STALL_SUMMARY="A confirmed kernel stall was already recorded in this boot; MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 cannot override FAIL."
    log_status "Kernel health" "FAIL" "$KERNEL_STALL_SUMMARY"
    return 1
  fi

  if read_unprivileged_live_kernel_logs; then
    if scan_kernel_text "$LIVE_KERNEL_LOGS"; then
      log_status "Kernel health" "PASS" "Source: ${KERNEL_SOURCE}"
      return 0
    else
      log_status "Kernel health" "FAIL" "Source: ${KERNEL_SOURCE}; stall/I-O error detected"
      return 1
    fi
  fi

  # Fallback to manual kernel snapshot
  local snap_diag=""
  local snap_rc=0
  snap_diag="$(validate_kernel_snapshot_file "$KERNEL_SNAPSHOT_PATH" "$min_snap_epoch")" || snap_rc=$?

  if [[ "$snap_rc" -eq 0 ]]; then
    KERNEL_SOURCE="manual snapshot: ${KERNEL_SNAPSHOT_PATH}"
    KERNEL_SNAPSHOT_AGE_DESC="$snap_diag"
    local snap_data
    snap_data="$(cat "$KERNEL_SNAPSHOT_PATH")"
    if scan_kernel_text "$snap_data"; then
      log_status "Kernel health" "PASS" "${KERNEL_SOURCE} (${KERNEL_SNAPSHOT_AGE_DESC})"
      return 0
    else
      log_status "Kernel health" "FAIL" "${KERNEL_SOURCE}; stall/I-O error found in snapshot"
      return 1
    fi
  fi

  KERNEL_STATUS="UNKNOWN"
  KERNEL_SOURCE="unavailable (${snap_diag})"
  KERNEL_SNAPSHOT_AGE_DESC="$snap_diag"

  log_status "Kernel health" "UNKNOWN" "Kernel logs are inaccessible without elevated privileges (${snap_diag})."
  printf 'To provide a current-boot kernel snapshot manually inside the VM, run:\n'
  printf '  sudo dmesg -T > ~/kernel-now.log\n'

  if is_unknown_kernel_accepted; then
    KERNEL_STATUS="WARN"
    KERNEL_OVERRIDE_USED="yes"
    log_status "Kernel override" "WARN" \
      "MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 accepted UNKNOWN kernel health for THIS invocation only (kernel stability is NOT verified)."
    return 0
  fi

  return 2
}

check_post_op_live_kernel() {
  local op_label="$1"
  if read_unprivileged_live_kernel_logs; then
    if ! scan_kernel_text "$LIVE_KERNEL_LOGS"; then
      log_status "Post-${op_label} kernel check" "FAIL" "Source: ${KERNEL_SOURCE}; stall/I-O error detected"
      return 1
    fi
    log_status "Post-${op_label} kernel check" "PASS" "Live logs clean (${KERNEL_SOURCE})"
    return 0
  fi
  log_info "Post-${op_label} kernel check: live logs unavailable; continuing under stage-entry static snapshot (NOT continuous monitoring)."
  return 0
}

enforce_kernel_gate() {
  local stage_name="$1"
  local min_snap_epoch="${2:-0}"
  local confirmed_prev_fail="${3:-0}"
  local rc=0
  assess_kernel_health "$min_snap_epoch" "$confirmed_prev_fail" || rc=$?
  if [[ "$rc" -eq 1 ]]; then
    printf '[FAIL] Blocking %s: confirmed kernel stall/error detected. Do NOT retry until investigated.\n' "$stage_name" >&2
    return 1
  fi
  if [[ "$rc" -eq 2 ]]; then
    printf '[FAIL] Blocking %s: kernel health is UNKNOWN.\n' "$stage_name" >&2
    printf 'Next safe action: capture a fresh snapshot in the VM with:\n' >&2
    printf '  sudo dmesg -T > ~/kernel-now.log\n' >&2
    printf 'Or explicitly override UNKNOWN (never FAIL) for a single run:\n' >&2
    printf '  MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 bash docker/vm/mesh-vm.sh %s\n' "$stage_name" >&2
    return 1
  fi
  return 0
}

# ---------------------------------------------------------------------------
# Project Docker resource cleanup verification (Read-only, no prune)
# ---------------------------------------------------------------------------

check_leftover_mesh_docker_resources() {
  local out_file="${1:-}"
  local containers="" volumes="" networks="" images=""
  local q_err=0
  containers="$(docker ps -a --filter "label=mesh.job_id" --format '{{.Names}} ({{.Status}})' 2>/dev/null)" || q_err=1
  volumes="$(docker volume ls --filter "label=mesh.job_id" --format '{{.Name}}' 2>/dev/null)" || q_err=1
  networks="$(docker network ls --filter "label=mesh.job_id" --format '{{.Name}}' 2>/dev/null)" || q_err=1
  images="$(docker images --format '{{.Repository}}:{{.Tag}}' "mesh-phase-b-*" 2>/dev/null)" || q_err=1

  if [[ "$q_err" -ne 0 ]]; then
    log_status "Docker cleanup check" "FAIL" "Failed to query Docker resources at ${RESOLVED_DOCKER_HOST}"
    if [[ -n "$out_file" ]]; then
      printf '%s | cleanup=FAIL | unable to query Docker resources\n' "$(utc_now)" >> "$out_file"
    fi
    return 1
  fi

  local found=0
  local detail=""
  if [[ -n "$containers" ]]; then
    found=1; detail="${detail} containers=[$(printf '%s\n' "$containers" | paste -sd, -)]"
  fi
  if [[ -n "$volumes" ]]; then
    found=1; detail="${detail} volumes=[$(printf '%s\n' "$volumes" | paste -sd, -)]"
  fi
  if [[ -n "$networks" ]]; then
    found=1; detail="${detail} networks=[$(printf '%s\n' "$networks" | paste -sd, -)]"
  fi
  if [[ -n "$images" ]]; then
    found=1; detail="${detail} temp_images=[$(printf '%s\n' "$images" | paste -sd, -)]"
  fi

  if [[ "$found" -eq 1 ]]; then
    log_status "Docker cleanup check" "FAIL" "Leftover project resources detected:${detail}"
    if [[ -n "$out_file" ]]; then
      printf '%s | cleanup=FAIL |%s\n' "$(utc_now)" "$detail" >> "$out_file"
    fi
    printf 'Inspect manually (do NOT run docker system prune):\n' >&2
    printf '  docker ps -a --filter "label=mesh.job_id"\n' >&2
    printf '  docker volume ls --filter "label=mesh.job_id"\n' >&2
    printf '  docker network ls --filter "label=mesh.job_id"\n' >&2
    printf '  docker images "mesh-phase-b-*"\n' >&2
    return 1
  fi

  log_status "Docker cleanup check" "PASS" "Zero leftover mesh containers, volumes, networks, or mesh-phase-b-* images"
  if [[ -n "$out_file" ]]; then
    printf '%s | cleanup=PASS\n' "$(utc_now)" >> "$out_file"
  fi
  return 0
}

# ---------------------------------------------------------------------------
# Run directory & metadata state management ($HOME/mesh-reports/YYYYMMDD-HHMMSS)
# ---------------------------------------------------------------------------

metadata_get() {
  local meta_file="$1"
  local key="$2"
  if [[ ! -f "$meta_file" ]]; then
    return 1
  fi
  local val=""
  val="$(awk -F'=' -v k="$key" 'BEGIN{found=0} $1 == k { sub(/^[^=]*=/, ""); print; found=1; exit } END{ if (!found) exit 1 }' "$meta_file")" || return 1
  printf '%s' "$val"
}

metadata_set() {
  local meta_file="$1"
  local key="$2"
  local value="$3"
  local tmp_file="${meta_file}.tmp.$$"
  if [[ -f "$meta_file" ]]; then
    awk -F'=' -v k="$key" '$1 != k {print}' "$meta_file" > "$tmp_file"
  else
    : > "$tmp_file"
  fi
  printf '%s=%s\n' "$key" "$value" >> "$tmp_file"
  mv -f "$tmp_file" "$meta_file"
  chmod 600 "$meta_file" 2>/dev/null || true
}

create_new_run_dir() {
  umask 077
  mkdir -p "$REPORTS_BASE"
  chmod 700 "$REPORTS_BASE" 2>/dev/null || true
  local stamp
  stamp="$(date -u +%Y%m%d-%H%M%S)"
  local candidate="${REPORTS_BASE}/${stamp}"
  local suffix=1
  while [[ -e "$candidate" ]]; do
    candidate="${REPORTS_BASE}/${stamp}-${suffix}"
    suffix=$((suffix + 1))
  done
  mkdir -p "$candidate"
  chmod 700 "$candidate" 2>/dev/null || true
  ACTIVE_RUN_DIR="$candidate"

  local meta="${ACTIVE_RUN_DIR}/run-metadata.txt"
  local rev="no-git"
  if [[ -d "${REPO_ROOT}/.git" ]] && command -v git >/dev/null 2>&1; then
    rev="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || printf 'unknown')"
  fi

  metadata_set "$meta" "run_id" "$(basename "$ACTIVE_RUN_DIR")"
  metadata_set "$meta" "created_utc" "$(utc_now)"
  metadata_set "$meta" "boot_id" "$(read_boot_id)"
  metadata_set "$meta" "created_uptime_s" "$(read_uptime_seconds)"
  metadata_set "$meta" "repo_root" "$REPO_ROOT"
  metadata_set "$meta" "repo_revision" "$rev"
  metadata_set "$meta" "os_pretty" "$(read_os_pretty)"
  metadata_set "$meta" "kernel_version" "$(uname -srm)"
  metadata_set "$meta" "cpu_count" "$(nproc 2>/dev/null || printf 'unknown')"
  metadata_set "$meta" "mem_total_mib" "$(read_mem_total_mib)"
  metadata_set "$meta" "setup_status" "NOT RUN"
  metadata_set "$meta" "build_status" "NOT RUN"
  metadata_set "$meta" "smoke_status" "NOT RUN"
  metadata_set "$meta" "test_status" "NOT RUN"
  metadata_set "$meta" "cleanup_status" "NOT RUN"
  metadata_set "$meta" "overall_failed" "0"
  metadata_set "$meta" "finalized" "0"
  metadata_set "$meta" "kernel_confirmed_fail" "0"
  metadata_set "$meta" "unknown_override_used" "no"
  metadata_set "$meta" "last_heavy_end_epoch" "0"
}

find_latest_run_dir() {
  if [[ -n "${MESH_VM_RUN_DIR:-}" ]] && [[ -d "${MESH_VM_RUN_DIR}" ]]; then
    printf '%s' "${MESH_VM_RUN_DIR}"
    return 0
  fi
  if [[ ! -d "$REPORTS_BASE" ]]; then
    return 1
  fi
  local latest=""
  latest="$(find "$REPORTS_BASE" -mindepth 1 -maxdepth 1 -type d -name '[0-9]*' 2>/dev/null | sort -r | head -n 1 || true)"
  if [[ -n "$latest" ]] && [[ -d "$latest" ]] && [[ -f "${latest}/run-metadata.txt" ]]; then
    printf '%s' "$latest"
    return 0
  fi
  return 1
}

init_or_resume_run_dir() {
  local stage_name="$1"
  local cur_boot
  cur_boot="$(read_boot_id)"
  local latest=""
  if latest="$(find_latest_run_dir)"; then
    local meta="${latest}/run-metadata.txt"
    local prev_boot prev_failed prev_finalized prev_stage_status
    prev_boot="$(metadata_get "$meta" "boot_id" || true)"
    prev_failed="$(metadata_get "$meta" "overall_failed" || printf '0')"
    prev_finalized="$(metadata_get "$meta" "finalized" || printf '0')"
    prev_stage_status="$(metadata_get "$meta" "${stage_name}_status" || printf 'NOT RUN')"

    if [[ "$prev_boot" != "$cur_boot" ]]; then
      log_status "Boot ID check" "WARN" \
        "Reboot detected since previous run $(basename "$latest") (${prev_boot} -> ${cur_boot}). Preserving old run and starting a fresh run."
      if [[ "$prev_finalized" != "1" ]]; then
        metadata_set "$meta" "reboot_detected" "yes (${prev_boot} -> ${cur_boot})"
        if [[ "$(metadata_get "$meta" "test_status" || true)" == "RUNNING" ]]; then
          metadata_set "$meta" "test_status" "INTERRUPTED"
        fi
        if [[ "$(metadata_get "$meta" "build_status" || true)" == "RUNNING" ]]; then
          metadata_set "$meta" "build_status" "INTERRUPTED"
        fi
        if [[ "$(metadata_get "$meta" "smoke_status" || true)" == "RUNNING" ]]; then
          metadata_set "$meta" "smoke_status" "INTERRUPTED"
        fi
      fi
      create_new_run_dir
      return 0
    fi

    if [[ "$prev_failed" == "1" ]] || [[ "$prev_finalized" == "1" ]] || [[ "$prev_stage_status" == "PASS" ]] || [[ "$prev_stage_status" == "FAIL" ]]; then
      create_new_run_dir
      return 0
    fi

    ACTIVE_RUN_DIR="$latest"
    log_info "Resuming active same-boot run directory: ${ACTIVE_RUN_DIR}"
    return 0
  fi

  create_new_run_dir
  log_info "Created new run directory: ${ACTIVE_RUN_DIR}"
}

record_stage_event() {
  local meta="$1"
  local stage="$2"
  local phase="$3"
  local status="$4"
  local note="${5:-}"
  local hist_file="${ACTIVE_RUN_DIR}/stage-history.log"
  metadata_set "$meta" "last_kernel_status" "$KERNEL_STATUS"
  metadata_set "$meta" "last_kernel_source" "$KERNEL_SOURCE"
  metadata_set "$meta" "last_kernel_snapshot_age" "$KERNEL_SNAPSHOT_AGE_DESC"
  printf '%s\tboot=%s\tuptime=%ss\tstage=%s\tphase=%s\tstatus=%s\tkernel=%s\tsource=%s\toverride=%s\t%s\n' \
    "$(utc_now)" "$(read_boot_id)" "$(read_uptime_seconds)" "$stage" "$phase" "$status" \
    "$KERNEL_STATUS" "$KERNEL_SOURCE" "$KERNEL_OVERRIDE_USED" "$note" >> "$hist_file"
}

check_run_boot_continuity() {
  local meta="${ACTIVE_RUN_DIR}/run-metadata.txt"
  local orig_boot cur_boot
  orig_boot="$(metadata_get "$meta" "boot_id" || true)"
  cur_boot="$(read_boot_id)"
  if [[ -n "$orig_boot" ]] && [[ "$orig_boot" != "$cur_boot" ]]; then
    log_status "Boot ID continuity" "FAIL" "Boot ID changed mid-run (${orig_boot} -> ${cur_boot}); stopping immediately."
    metadata_set "$meta" "reboot_detected" "yes (${orig_boot} -> ${cur_boot})"
    metadata_set "$meta" "overall_failed" "1"
    return 1
  fi
  return 0
}

# ---------------------------------------------------------------------------
# JUnit XML verification helper (uses Python stdlib only)
# ---------------------------------------------------------------------------

verify_junit_single_test() {
  local junit_file="$1"
  local expected_node_id="$2"
  local pytest_log_file="${3:-}"
  "$VENV_PYTHON" - "$junit_file" "$expected_node_id" "$pytest_log_file" <<'PY'
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

junit_path = Path(sys.argv[1])
expected_node = sys.argv[2]
log_path = Path(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] else None

if not junit_path.is_file() or junit_path.stat().st_size == 0:
    print(f"JUnit XML missing or empty: {junit_path}")
    raise SystemExit(1)

tree = ET.parse(junit_path)
root = tree.getroot()
cases = root.findall(".//testcase")
if len(cases) != 1:
    print(f"Expected exactly 1 testcase in JUnit XML, found {len(cases)}")
    raise SystemExit(1)

tc = cases[0]
tc_name = tc.attrib.get("name", "")
tc_cls = tc.attrib.get("classname", "")
expected_func = expected_node.split("::")[-1]
expected_mod = expected_node.split("::")[0].removesuffix(".py").replace("/", ".")

if tc_name != expected_func or expected_mod not in tc_cls:
    print(f"Node mismatch: got classname={tc_cls!r} name={tc_name!r}, expected {expected_node!r}")
    raise SystemExit(1)

for bad_tag in ("failure", "error", "skipped"):
    if tc.find(bad_tag) is not None:
        msg = tc.find(bad_tag).attrib.get("message", bad_tag)
        print(f"Testcase {expected_node} recorded {bad_tag}: {msg}")
        raise SystemExit(1)

if log_path is not None:
    if not log_path.is_file():
        print(f"Pytest output log missing: {log_path}")
        raise SystemExit(1)
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    summary_lines = [ln for ln in lines if re.match(r"^=+.*\s+in\s+[0-9.]+s.*=+$", ln.strip())]
    if not summary_lines:
        print(f"Pytest summary line missing in {log_path}")
        raise SystemExit(1)
    summary = summary_lines[-1]
    if not re.search(r"\b1 passed\b", summary):
        print(f"Pytest summary did not report '1 passed': {summary}")
        raise SystemExit(1)
    bad_kw = re.search(r"\b(failed|errors?|skipped|deselected|xfailed|xpassed)\b", summary)
    if bad_kw:
        print(f"Pytest summary reported unexpected outcome ({bad_kw.group(1)}): {summary}")
        raise SystemExit(1)

dur = tc.attrib.get("time", "0")
print(f"VERIFIED_PASS node={expected_node} time={dur}s")
PY
}

# ---------------------------------------------------------------------------
# Stage implementations
# ---------------------------------------------------------------------------

print_stage_banner() {
  local stage="$1"
  printf '\n============================================================\n'
  printf 'STAGE: %s\n' "$stage"
  printf 'Date/Time (UTC): %s\n' "$(utc_now)"
  printf 'Boot ID:         %s\n' "$(read_boot_id)"
  printf 'Uptime:          %s\n' "$(format_uptime_human)"
  printf 'Project Root:    %s\n' "$REPO_ROOT"
  printf '============================================================\n'
}

cmd_help() {
  cat <<'EOF'
Mesh Stage 2 VM Automation (docker/vm/mesh-vm.sh)

Usage:
  bash docker/vm/mesh-vm.sh <command>

Commands:
  check    Read-only preflight check (OS, uv, Python 3.11, rootless Docker, cgroups, RAM/disk, kernel)
  setup    Run 'uv sync --frozen' inside the VM using existing uv and Python 3.11
  build    Sequentially build the 4 Stage 2 Docker images (with health & timeout guards)
  smoke    Run the benign Docker smoke test only (MESH_REQUIRE_DOCKER=1)
  test     Run all 14 Docker-marked tests sequentially (requires same-boot smoke PASS)
  report   Generate Markdown report under $HOME/mesh-reports/<run_id>/report.md
  help     Show this help message

Environment variables:
  MESH_VM_DRY_RUN=1                 Preview commands safely (works in WSL; executes nothing live)
  MESH_VM_ACCEPT_UNKNOWN_KERNEL=1   Temporarily downgrade UNKNOWN kernel health to WARN (never FAIL)
  MESH_VM_BUILD_TIMEOUT_SECONDS=900 Per-image build timeout in seconds (default: 900)
  MESH_VM_TEST_TIMEOUT_SECONDS=180  Per-test pytest timeout in seconds (default: 180)
  MESH_VM_RUN_DIR=<path>            Target a specific run directory for 'report'
EOF
}

cmd_check() {
  print_stage_banner "check (read-only preflight)"

  if is_dry_run; then
    log_dry "Would verify non-WSL VirtualBox VM environment, non-root user, OS, CPU/RAM/disk."
    log_dry "Would verify project files under ${REPO_ROOT}."
    log_dry "Would locate uv (PATH or \$HOME/.uv-tools/bin/uv) and check Python 3.11 offline."
    log_dry "Would validate rootless Docker socket \$XDG_RUNTIME_DIR/docker.sock, cgroup v2, and SDK ping."
    log_dry "Would inspect current-boot kernel logs (journalctl / dmesg / ~/kernel-now.log) read-only."
    log_dry "Would inspect leftover project containers/volumes/networks/mesh-phase-b-* images."
    return 0
  fi

  local failures=0
  local warnings=0
  local setup_needed=0
  local kernel_unknown=0

  require_not_wsl "check" || return 1
  require_non_root || return 1

  log_info "OS: $(read_os_pretty) | Kernel: $(uname -srm) | Arch: $(uname -m)"
  local virt="unknown"
  if command -v systemd-detect-virt >/dev/null 2>&1; then
    virt="$(systemd-detect-virt 2>/dev/null || printf 'none')"
  elif [[ -r /sys/class/dmi/id/product_name ]]; then
    virt="$(tr -d '\0\n' < /sys/class/dmi/id/product_name 2>/dev/null || printf 'unknown')"
  fi
  log_info "Virtualization: ${virt} | User: $(id -un) (uid=$(id -u)) | CPUs: $(nproc 2>/dev/null || printf '?') | Load: $(cat /proc/loadavg 2>/dev/null || printf 'unknown')"

  check_project_files || failures=$((failures + 1))

  local py_rc=0
  check_python_and_uv 1 || py_rc=$?
  if [[ "$py_rc" -eq 1 ]]; then
    failures=$((failures + 1))
  elif [[ "$py_rc" -eq 2 ]]; then
    setup_needed=1
    warnings=$((warnings + 1))
  fi

  local sdk_ready=0
  if [[ "$py_rc" -eq 0 ]]; then
    sdk_ready=1
  fi
  if ! verify_docker_daemon_and_cgroups "$sdk_ready"; then
    failures=$((failures + 1))
  fi

  if ! check_memory_threshold; then
    failures=$((failures + 1))
  fi

  local disk_rc=0
  check_disk_threshold "$REPO_ROOT" "project" "$MIN_DISK_TEST_MIB" || disk_rc=$?
  if [[ "$disk_rc" -eq 1 ]]; then
    failures=$((failures + 1))
  elif [[ "$disk_rc" -eq 2 ]]; then
    warnings=$((warnings + 1))
  fi

  if [[ -n "$DOCKER_ROOT_DIR" ]] && [[ -e "$DOCKER_ROOT_DIR" ]]; then
    local d_rc=0
    check_disk_threshold "$DOCKER_ROOT_DIR" "docker-storage (build min 4GiB)" "$MIN_DISK_BUILD_MIB" || d_rc=$?
    if [[ "$d_rc" -eq 1 ]]; then
      failures=$((failures + 1))
    elif [[ "$d_rc" -eq 2 ]]; then
      warnings=$((warnings + 1))
    fi
  else
    local h_rc=0
    check_disk_threshold "$HOME" "home (build min 4GiB)" "$MIN_DISK_BUILD_MIB" || h_rc=$?
    if [[ "$h_rc" -eq 1 ]]; then
      failures=$((failures + 1))
    elif [[ "$h_rc" -eq 2 ]]; then
      warnings=$((warnings + 1))
    fi
  fi

  local k_rc=0
  assess_kernel_health 0 0 || k_rc=$?
  if [[ "$k_rc" -eq 1 ]]; then
    failures=$((failures + 1))
  elif [[ "$k_rc" -eq 2 ]]; then
    kernel_unknown=1
  fi
  if [[ "$KERNEL_STATUS" == "WARN" ]]; then
    warnings=$((warnings + 1))
  fi

  if [[ -n "$RESOLVED_DOCKER_HOST" ]]; then
    if ! check_leftover_mesh_docker_resources ""; then
      failures=$((failures + 1))
    fi
  else
    log_status "Docker cleanup check" "NOT RUN" "Docker endpoint unavailable"
  fi

  printf '\n--- Preflight Summary ---\n'
  if [[ "$failures" -gt 0 ]]; then
    log_status "Preflight" "FAIL" "${failures} critical check(s) failed."
    return 1
  fi
  if [[ "$kernel_unknown" -eq 1 ]]; then
    log_status "Preflight" "UNKNOWN" "Kernel health is UNKNOWN; heavy stages (build/smoke/test) will block until resolved."
    return 2
  fi
  if [[ "$setup_needed" -eq 1 ]]; then
    log_status "Preflight" "WARN" "Setup required: run 'bash docker/vm/mesh-vm.sh setup' then re-run check."
    return 0
  fi
  if [[ "$warnings" -gt 0 ]]; then
    log_status "Preflight" "WARN" "Passed with ${warnings} warning(s)."
    return 0
  fi
  log_status "Preflight" "PASS" "All preflight checks passed."
  return 0
}

cmd_setup() {
  print_stage_banner "setup (uv sync --frozen)"

  if is_dry_run; then
    locate_uv || UV_BIN="\$HOME/.uv-tools/bin/uv"
    log_dry "Would verify non-WSL VM, non-root user, project files, and existing Python 3.11."
    log_dry "Would run inside ${REPO_ROOT}:"
    log_dry "  UV_PYTHON_DOWNLOADS=never ${UV_BIN} sync --frozen"
    log_dry "Would verify .venv/bin/python and 'import docker' without contacting Docker daemon unless checking rootless ping."
    return 0
  fi

  require_not_wsl "setup" || return 1
  require_non_root || return 1
  check_project_files || return 1

  if ! locate_uv; then
    log_status "uv executable" "FAIL" "uv not found in PATH or ${HOME}/.uv-tools/bin/uv"
    return 1
  fi
  PYTHON_311_BIN="$(UV_PYTHON_DOWNLOADS=never "$UV_BIN" python find 3.11 2>/dev/null || true)"
  if [[ -z "$PYTHON_311_BIN" ]] || [[ ! -x "$PYTHON_311_BIN" ]]; then
    log_status "Python 3.11" "FAIL" "Python 3.11 missing; install via uv before running setup."
    return 1
  fi

  init_or_resume_run_dir "setup"
  local meta="${ACTIVE_RUN_DIR}/run-metadata.txt"
  local setup_log="${ACTIVE_RUN_DIR}/setup.log"

  metadata_set "$meta" "setup_status" "RUNNING"
  metadata_set "$meta" "uv_version" "$("$UV_BIN" --version 2>&1 || printf 'unknown')"
  record_stage_event "$meta" "setup" "start" "RUNNING" ""

  local t0 t1 dur rc=0
  t0="$(epoch_now)"
  log_info "Running: UV_PYTHON_DOWNLOADS=never ${UV_BIN} sync --frozen (logging to ${setup_log})"
  (
    cd "$REPO_ROOT" && UV_PYTHON_DOWNLOADS=never "$UV_BIN" sync --frozen --python "$PYTHON_311_BIN"
  ) >"$setup_log" 2>&1 || rc=$?
  t1="$(epoch_now)"
  dur=$((t1 - t0))

  metadata_set "$meta" "setup_duration_s" "$dur"
  if [[ "$rc" -ne 0 ]]; then
    metadata_set "$meta" "setup_status" "FAIL"
    metadata_set "$meta" "overall_failed" "1"
    record_stage_event "$meta" "setup" "end" "FAIL" "exit=${rc} duration=${dur}s"
    log_status "Setup" "FAIL" "uv sync --frozen exited with code ${rc} after ${dur}s (see ${setup_log})"
    return "$rc"
  fi

  if ! check_python_and_uv 0; then
    metadata_set "$meta" "setup_status" "FAIL"
    metadata_set "$meta" "overall_failed" "1"
    record_stage_event "$meta" "setup" "end" "FAIL" "post-setup venv/SDK verification failed"
    return 1
  fi

  metadata_set "$meta" "python_version" "$("$VENV_PYTHON" --version 2>&1 || printf 'unknown')"
  metadata_set "$meta" "docker_sdk_version" "$("$VENV_PYTHON" -c "import docker; print(docker.__version__)" 2>/dev/null || printf 'unknown')"

  if verify_docker_daemon_and_cgroups 1; then
    metadata_set "$meta" "docker_cli_version" "$(docker version --format '{{.Client.Version}}' 2>/dev/null || printf 'unknown')"
    metadata_set "$meta" "docker_server_version" "$(docker version --format '{{.Server.Version}}' 2>/dev/null || printf 'unknown')"
    metadata_set "$meta" "rootless_verified" "PASS"
    metadata_set "$meta" "cgroup_verified" "PASS"
    metadata_set "$meta" "sdk_ping_verified" "PASS"
  else
    metadata_set "$meta" "setup_status" "FAIL"
    metadata_set "$meta" "overall_failed" "1"
    record_stage_event "$meta" "setup" "end" "FAIL" "Docker SDK ping failed after setup"
    return 1
  fi

  metadata_set "$meta" "setup_status" "PASS"
  record_stage_event "$meta" "setup" "end" "PASS" "duration=${dur}s"
  log_status "Setup" "PASS" "uv sync --frozen and Docker SDK ping succeeded in ${dur}s."
  printf 'Next step: run preflight again to inspect full status:\n  bash docker/vm/mesh-vm.sh check\n'
  return 0
}

cmd_build() {
  resolve_timeouts || return 1
  print_stage_banner "build (4 sequential Docker images)"

  if is_dry_run; then
    if is_unknown_kernel_accepted; then
      log_dry "MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 enabled (would downgrade UNKNOWN kernel to WARN for this invocation only)."
    elif [[ -n "${MESH_VM_ACCEPT_UNKNOWN_KERNEL:-}" ]]; then
      log_dry "MESH_VM_ACCEPT_UNKNOWN_KERNEL='${MESH_VM_ACCEPT_UNKNOWN_KERNEL}' ignored (only exact '1' enables override)."
    fi
    log_dry "Would verify non-WSL VM, boot ID, kernel health, MemAvailable >= ${MIN_RAM_FAIL_MIB} MiB, disk >= ${MIN_DISK_BUILD_MIB} MiB, rootless Docker."
    log_dry "Build timeout per image: ${BUILD_TIMEOUT_SECONDS}s (no automatic --no-cache, no parallel builds, no auto-retry)."
    local spec tag df ctx
    for spec in "${EXPECTED_IMAGES[@]}"; do
      IFS='|' read -r tag df ctx <<< "$spec"
      log_dry "Would run: timeout --signal=TERM --kill-after=15 ${BUILD_TIMEOUT_SECONDS}s docker build -f ${REPO_ROOT}/${df} -t ${tag} ${REPO_ROOT}/${ctx}"
    done
    return 0
  fi

  require_not_wsl "build" || return 1
  require_non_root || return 1
  check_project_files || return 1
  check_python_and_uv 0 || return 1
  verify_docker_daemon_and_cgroups 1 || return 1

  init_or_resume_run_dir "build"
  local meta="${ACTIVE_RUN_DIR}/run-metadata.txt"
  local build_log="${ACTIVE_RUN_DIR}/build.log"
  local prev_fail stage_prev_end
  prev_fail="$(metadata_get "$meta" "kernel_confirmed_fail" || printf '0')"
  stage_prev_end="$(metadata_get "$meta" "last_heavy_end_epoch" || printf '0')"

  check_run_boot_continuity || return 1
  if ! enforce_kernel_gate "build" "$stage_prev_end" "$prev_fail"; then
    if [[ "$KERNEL_STATUS" == "FAIL" ]]; then
      metadata_set "$meta" "kernel_confirmed_fail" "1"
      metadata_set "$meta" "build_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "build" "entry" "FAIL" "kernel gate failed"
      return 1
    fi
    record_stage_event "$meta" "build" "entry" "UNKNOWN" "blocked before build; existing progress preserved"
    return 2
  fi
  if [[ "$KERNEL_OVERRIDE_USED" == "yes" ]]; then
    metadata_set "$meta" "unknown_override_used" "yes"
    metadata_set "$meta" "build_kernel_mode" "unknown-override (WARN)"
  elif [[ "$KERNEL_SOURCE" == live:* ]]; then
    metadata_set "$meta" "build_kernel_mode" "live (${KERNEL_SOURCE})"
  else
    metadata_set "$meta" "build_kernel_mode" "static-snapshot at stage start (NOT continuous monitoring)"
  fi
  if [[ -n "$KERNEL_WARNINGS_TEXT" ]]; then
    printf '[%s] (build-entry)\n%s\n' "$(utc_now)" "$KERNEL_WARNINGS_TEXT" >> "${ACTIVE_RUN_DIR}/kernel-warnings.log"
  fi

  metadata_set "$meta" "build_status" "RUNNING"
  metadata_set "$meta" "build_timeout_s" "$BUILD_TIMEOUT_SECONDS"
  metadata_set "$meta" "docker_cli_version" "$(docker version --format '{{.Client.Version}}' 2>/dev/null || printf 'unknown')"
  metadata_set "$meta" "docker_server_version" "$(docker version --format '{{.Server.Version}}' 2>/dev/null || printf 'unknown')"
  metadata_set "$meta" "rootless_verified" "PASS"
  metadata_set "$meta" "cgroup_verified" "PASS"
  metadata_set "$meta" "sdk_ping_verified" "PASS"

  local idx=0
  local spec tag df ctx
  for spec in "${EXPECTED_IMAGES[@]}"; do
    idx=$((idx + 1))
    IFS='|' read -r tag df ctx <<< "$spec"

    if [[ "$(metadata_get "$meta" "build_img_${idx}_result" || true)" == "PASS" ]] && docker image inspect "$tag" >/dev/null 2>&1; then
      log_status "Build ${tag}" "PASS" "Already built in this same-boot run (resuming)"
      continue
    fi

    check_run_boot_continuity || return 1
    prev_fail="$(metadata_get "$meta" "kernel_confirmed_fail" || printf '0')"

    if ! enforce_kernel_gate "build (${tag})" "$stage_prev_end" "$prev_fail"; then
      if [[ "$KERNEL_STATUS" == "FAIL" ]]; then
        metadata_set "$meta" "kernel_confirmed_fail" "1"
        metadata_set "$meta" "build_status" "FAIL"
        metadata_set "$meta" "overall_failed" "1"
        record_stage_event "$meta" "build" "pre-${tag}" "FAIL" "kernel gate failed"
        return 1
      fi
      metadata_set "$meta" "build_status" "INTERRUPTED"
      record_stage_event "$meta" "build" "pre-${tag}" "UNKNOWN" "snapshot expired mid-build; completed images preserved for resume"
      return 2
    fi
    if [[ "$KERNEL_OVERRIDE_USED" == "yes" ]]; then
      metadata_set "$meta" "unknown_override_used" "yes"
    fi
    if [[ -n "$KERNEL_WARNINGS_TEXT" ]]; then
      printf '[%s] (%s)\n%s\n' "$(utc_now)" "$tag" "$KERNEL_WARNINGS_TEXT" >> "${ACTIVE_RUN_DIR}/kernel-warnings.log"
    fi

    if ! check_memory_threshold || ! check_disk_threshold "${DOCKER_ROOT_DIR:-$HOME}" "docker-storage" "$MIN_DISK_BUILD_MIB"; then
      metadata_set "$meta" "build_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "build" "pre-${tag}" "FAIL" "resource check failed"
      return 1
    fi
    if ! docker info >/dev/null 2>&1; then
      log_status "Docker daemon" "FAIL" "Daemon unresponsive before building ${tag}"
      metadata_set "$meta" "build_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "build" "pre-${tag}" "FAIL" "docker daemon unresponsive"
      return 1
    fi

    log_info "Building [${idx}/4] ${tag} (timeout ${BUILD_TIMEOUT_SECONDS}s)..."
    record_stage_event "$meta" "build" "start-${tag}" "RUNNING" "dockerfile=${df}"
    local hb_file="${ACTIVE_RUN_DIR}/heartbeat-build-${idx}.log"
    start_heartbeat "$hb_file" "build:${tag}"

    local t0 t1 dur rc=0
    t0="$(epoch_now)"
    {
      printf '=== [%s] BUILD %s (-f %s %s) ===\n' "$(utc_now)" "$tag" "$df" "$ctx"
      timeout --signal=TERM --kill-after=15 "${BUILD_TIMEOUT_SECONDS}s" \
        docker build -f "${REPO_ROOT}/${df}" -t "$tag" "${REPO_ROOT}/${ctx}"
    } >> "$build_log" 2>&1 || rc=$?
    t1="$(epoch_now)"
    dur=$((t1 - t0))
    stop_heartbeat
    metadata_set "$meta" "last_heavy_end_epoch" "$t1"

    local hb_summary
    hb_summary="$(summarize_heartbeat "$hb_file" "build:${tag}")"
    printf '%s\n' "$hb_summary" >> "${ACTIVE_RUN_DIR}/heartbeat-summary.log"

    if [[ "$rc" -ne 0 ]]; then
      local fail_reason="exit=${rc}"
      if [[ "$rc" -eq 124 ]] || [[ "$rc" -eq 137 ]]; then
        fail_reason="TIMEOUT after ${BUILD_TIMEOUT_SECONDS}s (exit=${rc}; note: a guest-wide freeze prevents timeout enforcement)"
      fi
      metadata_set "$meta" "build_img_${idx}_result" "FAIL (${fail_reason}, ${dur}s)"
      metadata_set "$meta" "build_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "build" "end-${tag}" "FAIL" "$fail_reason"
      log_status "Build ${tag}" "FAIL" "${fail_reason} (see ${build_log})"
      return "$rc"
    fi

    local img_id=""
    img_id="$(docker image inspect "$tag" --format '{{.Id}}' 2>/dev/null || true)"
    if [[ -z "$img_id" ]]; then
      metadata_set "$meta" "build_img_${idx}_result" "FAIL (image missing after build, ${dur}s)"
      metadata_set "$meta" "build_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "build" "end-${tag}" "FAIL" "image not found after build"
      log_status "Build ${tag}" "FAIL" "Image missing after build"
      return 1
    fi

    metadata_set "$meta" "build_img_${idx}_tag" "$tag"
    metadata_set "$meta" "build_img_${idx}_id" "$img_id"
    metadata_set "$meta" "build_img_${idx}_duration_s" "$dur"
    metadata_set "$meta" "build_img_${idx}_result" "PASS"
    log_status "Build ${tag}" "PASS" "id=${img_id} duration=${dur}s"
    record_stage_event "$meta" "build" "end-${tag}" "PASS" "id=${img_id} duration=${dur}s"

    if ! check_post_op_live_kernel "build:${tag}"; then
      metadata_set "$meta" "kernel_confirmed_fail" "1"
      metadata_set "$meta" "build_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "build" "post-${tag}" "FAIL" "post-build kernel stall detected"
      return 1
    fi
  done

  metadata_set "$meta" "build_status" "PASS"
  log_status "Build stage" "PASS" "All 4 Docker images built sequentially."
  printf 'Next step: refresh kernel snapshot if logs are restricted, then run:\n  bash docker/vm/mesh-vm.sh smoke\n'
  return 0
}

verify_required_images_present() {
  local spec tag _df _ctx
  for spec in "${EXPECTED_IMAGES[@]}"; do
    IFS='|' read -r tag _df _ctx <<< "$spec"
    if ! docker image inspect "$tag" >/dev/null 2>&1; then
      log_status "Image prerequisite" "FAIL" "Missing required image: ${tag} (run: bash docker/vm/mesh-vm.sh build)"
      return 1
    fi
  done
  log_status "Image prerequisites" "PASS" "All 4 required sandbox/proxy images exist locally"
  return 0
}

cmd_smoke() {
  resolve_timeouts || return 1
  print_stage_banner "smoke (benign Docker smoke test)"

  if is_dry_run; then
    locate_uv || UV_BIN="\$HOME/.uv-tools/bin/uv"
    if is_unknown_kernel_accepted; then
      log_dry "MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 enabled (would downgrade UNKNOWN kernel to WARN for this invocation only)."
    fi
    log_dry "Would verify non-WSL VM, rootless Docker, 4 images, Python SDK ping, resources, boot ID, kernel health."
    log_dry "Would run (timeout ${TEST_TIMEOUT_SECONDS}s):"
    log_dry "  MESH_REQUIRE_DOCKER=1 MESH_DOCKER_TEST_MEM_MB=1024 UV_PYTHON_DOWNLOADS=never ${UV_BIN} run --offline --frozen --no-sync pytest -m docker --junitxml=\$RUN_DIR/smoke-junit.xml -v ${SMOKE_NODE_ID}"
    log_dry "Would verify JUnit XML shows exactly 1 executed PASS for ${SMOKE_NODE_ID}."
    log_dry "Would verify zero leftover mesh containers/volumes/networks/mesh-phase-b-* images."
    return 0
  fi

  require_not_wsl "smoke" || return 1
  require_non_root || return 1
  check_project_files || return 1
  check_python_and_uv 0 || return 1
  verify_docker_daemon_and_cgroups 1 || return 1
  verify_required_images_present || return 1
  check_memory_threshold || return 1
  check_disk_threshold "$REPO_ROOT" "project" "$MIN_DISK_TEST_MIB" || return 1

  init_or_resume_run_dir "smoke"
  local meta="${ACTIVE_RUN_DIR}/run-metadata.txt"
  local smoke_log="${ACTIVE_RUN_DIR}/smoke.log"
  local junit_xml="${ACTIVE_RUN_DIR}/smoke-junit.xml"
  local cleanup_log="${ACTIVE_RUN_DIR}/cleanup.log"

  check_run_boot_continuity || return 1
  local prev_fail prev_end
  prev_fail="$(metadata_get "$meta" "kernel_confirmed_fail" || printf '0')"
  prev_end="$(metadata_get "$meta" "last_heavy_end_epoch" || printf '0')"

  if ! enforce_kernel_gate "smoke" "$prev_end" "$prev_fail"; then
    if [[ "$KERNEL_STATUS" == "FAIL" ]]; then
      metadata_set "$meta" "kernel_confirmed_fail" "1"
      metadata_set "$meta" "smoke_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "smoke" "entry" "FAIL" "kernel gate failed"
      return 1
    fi
    record_stage_event "$meta" "smoke" "entry" "UNKNOWN" "blocked before smoke; existing progress preserved"
    return 2
  fi
  if [[ "$KERNEL_OVERRIDE_USED" == "yes" ]]; then
    metadata_set "$meta" "unknown_override_used" "yes"
    metadata_set "$meta" "smoke_kernel_mode" "unknown-override (WARN)"
  elif [[ "$KERNEL_SOURCE" == live:* ]]; then
    metadata_set "$meta" "smoke_kernel_mode" "live (${KERNEL_SOURCE})"
  else
    metadata_set "$meta" "smoke_kernel_mode" "static-snapshot at stage start (NOT continuous monitoring)"
  fi

  metadata_set "$meta" "smoke_status" "RUNNING"
  metadata_set "$meta" "test_timeout_s" "$TEST_TIMEOUT_SECONDS"
  record_stage_event "$meta" "smoke" "start" "RUNNING" "$SMOKE_NODE_ID"

  local hb_file="${ACTIVE_RUN_DIR}/heartbeat-smoke.log"
  start_heartbeat "$hb_file" "smoke"

  local t0 t1 dur rc=0
  t0="$(epoch_now)"
  (
    cd "$REPO_ROOT" && \
      timeout --signal=TERM --kill-after=15 "${TEST_TIMEOUT_SECONDS}s" \
      env MESH_REQUIRE_DOCKER=1 MESH_DOCKER_TEST_MEM_MB=1024 UV_PYTHON_DOWNLOADS=never \
      "$UV_BIN" run --offline --frozen --no-sync pytest -m docker --junitxml="$junit_xml" -v "$SMOKE_NODE_ID"
  ) >"$smoke_log" 2>&1 || rc=$?
  t1="$(epoch_now)"
  dur=$((t1 - t0))
  stop_heartbeat
  metadata_set "$meta" "last_heavy_end_epoch" "$t1"
  metadata_set "$meta" "smoke_duration_s" "$dur"

  summarize_heartbeat "$hb_file" "smoke" >> "${ACTIVE_RUN_DIR}/heartbeat-summary.log"

  local junit_out="" junit_rc=0
  junit_out="$(verify_junit_single_test "$junit_xml" "$SMOKE_NODE_ID" "$smoke_log" 2>&1)" || junit_rc=$?

  local cleanup_rc=0
  check_leftover_mesh_docker_resources "$cleanup_log" || cleanup_rc=$?
  if [[ "$cleanup_rc" -ne 0 ]]; then
    metadata_set "$meta" "cleanup_status" "FAIL"
  elif [[ "$(metadata_get "$meta" "cleanup_status" || printf 'NOT RUN')" != "FAIL" ]]; then
    metadata_set "$meta" "cleanup_status" "PASS"
  fi

  if [[ "$rc" -ne 0 ]] || [[ "$junit_rc" -ne 0 ]] || [[ "$cleanup_rc" -ne 0 ]]; then
    local fail_tag="FAIL"
    if [[ "$rc" -eq 124 ]] || [[ "$rc" -eq 137 ]]; then
      fail_tag="FAIL (TIMEOUT after ${TEST_TIMEOUT_SECONDS}s)"
    fi
    metadata_set "$meta" "smoke_status" "$fail_tag"
    metadata_set "$meta" "overall_failed" "1"
    record_stage_event "$meta" "smoke" "end" "$fail_tag" "pytest_rc=${rc} junit_rc=${junit_rc} cleanup_rc=${cleanup_rc}"
    log_status "Smoke test" "FAIL" "pytest_rc=${rc} junit=${junit_out} duration=${dur}s (see ${smoke_log})"
    return 1
  fi

  if ! check_post_op_live_kernel "smoke"; then
    metadata_set "$meta" "kernel_confirmed_fail" "1"
    metadata_set "$meta" "smoke_status" "FAIL"
    metadata_set "$meta" "overall_failed" "1"
    record_stage_event "$meta" "smoke" "post" "FAIL" "post-smoke kernel stall detected"
    return 1
  fi

  metadata_set "$meta" "smoke_status" "PASS"
  record_stage_event "$meta" "smoke" "end" "PASS" "$junit_out"
  log_status "Smoke test" "PASS" "${junit_out} (duration=${dur}s)"
  printf 'Next step: refresh kernel snapshot if logs are restricted, then run:\n  bash docker/vm/mesh-vm.sh test\n'
  return 0
}

cmd_test() {
  resolve_timeouts || return 1
  print_stage_banner "test (14 sequential Docker-marked tests)"

  if is_dry_run; then
    locate_uv || UV_BIN="\$HOME/.uv-tools/bin/uv"
    if is_unknown_kernel_accepted; then
      log_dry "MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 enabled (would downgrade UNKNOWN kernel to WARN for this invocation only)."
    fi
    log_dry "Would verify same-boot preliminary smoke PASS, non-WSL VM, rootless Docker, 4 images, Python SDK ping, resources, boot ID, kernel health."
    log_dry "Would collect Docker tests via:"
    log_dry "  UV_PYTHON_DOWNLOADS=never ${UV_BIN} run --offline --frozen --no-sync pytest --collect-only -m docker -q tests/stage2 tests/security"
    log_dry "Would verify collected inventory matches the ${#EXPECTED_DOCKER_TESTS[@]} expected Docker-marked tests."
    local idx=0 node
    for node in "${EXPECTED_DOCKER_TESTS[@]}"; do
      idx=$((idx + 1))
      log_dry "Would run [${idx}/${#EXPECTED_DOCKER_TESTS[@]}] (timeout ${TEST_TIMEOUT_SECONDS}s): MESH_REQUIRE_DOCKER=1 MESH_DOCKER_TEST_MEM_MB=1024 UV_PYTHON_DOWNLOADS=never ${UV_BIN} run --offline --frozen --no-sync pytest -m docker --junitxml=\$RUN_DIR/junit-${idx}.xml -v ${node}"
      log_dry "Would verify JUnit XML PASS + cleanup verification + kernel check after test ${idx}."
    done
    return 0
  fi

  require_not_wsl "test" || return 1
  require_non_root || return 1
  check_project_files || return 1
  check_python_and_uv 0 || return 1
  verify_docker_daemon_and_cgroups 1 || return 1
  verify_required_images_present || return 1
  check_memory_threshold || return 1
  check_disk_threshold "$REPO_ROOT" "project" "$MIN_DISK_TEST_MIB" || return 1

  init_or_resume_run_dir "test"
  local meta="${ACTIVE_RUN_DIR}/run-metadata.txt"
  local tests_log="${ACTIVE_RUN_DIR}/tests.log"
  local cleanup_log="${ACTIVE_RUN_DIR}/cleanup.log"
  local results_tsv="${ACTIVE_RUN_DIR}/test-results.tsv"

  check_run_boot_continuity || return 1
  if [[ "$(metadata_get "$meta" "smoke_status" || printf 'NOT RUN')" != "PASS" ]]; then
    log_status "Preliminary smoke gate" "FAIL" "A same-boot smoke test PASS is required before running all 14 Docker tests."
    printf 'Run first:\n  bash docker/vm/mesh-vm.sh smoke\n' >&2
    return 1
  fi

  local stage_prev_end prev_fail
  prev_fail="$(metadata_get "$meta" "kernel_confirmed_fail" || printf '0')"
  stage_prev_end="$(metadata_get "$meta" "last_heavy_end_epoch" || printf '0')"

  if ! enforce_kernel_gate "test" "$stage_prev_end" "$prev_fail"; then
    if [[ "$KERNEL_STATUS" == "FAIL" ]]; then
      metadata_set "$meta" "kernel_confirmed_fail" "1"
      metadata_set "$meta" "test_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "test" "entry" "FAIL" "kernel gate failed"
      return 1
    fi
    record_stage_event "$meta" "test" "entry" "UNKNOWN" "blocked before test; smoke PASS preserved for same-boot resume"
    return 2
  fi
  if [[ "$KERNEL_OVERRIDE_USED" == "yes" ]]; then
    metadata_set "$meta" "unknown_override_used" "yes"
    metadata_set "$meta" "test_kernel_mode" "unknown-override (WARN)"
  elif [[ "$KERNEL_SOURCE" == live:* ]]; then
    metadata_set "$meta" "test_kernel_mode" "live (${KERNEL_SOURCE})"
  else
    metadata_set "$meta" "test_kernel_mode" "static-snapshot at stage start (NOT continuous monitoring)"
  fi

  # Collect and verify exact 14-test inventory
  local collect_out="" collect_rc=0
  collect_out="$(
    cd "$REPO_ROOT" && \
      UV_PYTHON_DOWNLOADS=never "$UV_BIN" run --offline --frozen --no-sync pytest \
      --collect-only -m docker -q tests/stage2 tests/security 2>&1
  )" || collect_rc=$?
  if [[ "$collect_rc" -ne 0 ]]; then
    log_status "Test collection" "FAIL" "pytest --collect-only failed (exit=${collect_rc})"
    printf '%s\n' "$collect_out" >> "$tests_log"
    metadata_set "$meta" "test_status" "FAIL"
    metadata_set "$meta" "overall_failed" "1"
    return 1
  fi

  local collected_nodes=()
  local line
  while IFS= read -r line; do
    if [[ "$line" == tests/*::* ]]; then
      collected_nodes+=("$line")
    fi
  done <<< "$collect_out"

  local missing_nodes=() extra_nodes=()
  local exp act found
  for exp in "${EXPECTED_DOCKER_TESTS[@]}"; do
    found=0
    for act in "${collected_nodes[@]}"; do
      if [[ "$act" == "$exp" ]]; then found=1; break; fi
    done
    if [[ "$found" -eq 0 ]]; then missing_nodes+=("$exp"); fi
  done
  for act in "${collected_nodes[@]}"; do
    found=0
    for exp in "${EXPECTED_DOCKER_TESTS[@]}"; do
      if [[ "$exp" == "$act" ]]; then found=1; break; fi
    done
    if [[ "$found" -eq 0 ]]; then extra_nodes+=("$act"); fi
  done

  metadata_set "$meta" "expected_test_count" "${#EXPECTED_DOCKER_TESTS[@]}"
  metadata_set "$meta" "collected_test_count" "${#collected_nodes[@]}"
  if [[ "${#missing_nodes[@]}" -gt 0 ]] || [[ "${#extra_nodes[@]}" -gt 0 ]]; then
    log_status "Test inventory" "FAIL" \
      "Collected ${#collected_nodes[@]} tests vs expected ${#EXPECTED_DOCKER_TESTS[@]} (missing=${#missing_nodes[@]}, extra=${#extra_nodes[@]})"
    metadata_set "$meta" "missing_tests" "${missing_nodes[*]:-none}"
    metadata_set "$meta" "unexpected_tests" "${extra_nodes[*]:-none}"
    metadata_set "$meta" "test_status" "FAIL"
    metadata_set "$meta" "overall_failed" "1"
    return 1
  fi
  log_status "Test inventory" "PASS" "Collected exact ${#EXPECTED_DOCKER_TESTS[@]} expected Docker-marked tests"

  if [[ ! -f "$results_tsv" ]]; then
    : > "$results_tsv"
  fi
  metadata_set "$meta" "test_status" "RUNNING"
  metadata_set "$meta" "test_timeout_s" "$TEST_TIMEOUT_SECONDS"
  record_stage_event "$meta" "test" "start" "RUNNING" "count=${#EXPECTED_DOCKER_TESTS[@]}"

  local idx=0 passed=0
  local node
  for node in "${EXPECTED_DOCKER_TESTS[@]}"; do
    idx=$((idx + 1))

    if grep -qF "${idx}	${node}	PASS	" "$results_tsv" 2>/dev/null; then
      passed=$((passed + 1))
      log_status "Test [${idx}/${#EXPECTED_DOCKER_TESTS[@]}]" "PASS" "${node} (already passed in this same-boot run)"
      continue
    fi

    check_run_boot_continuity || return 1
    prev_fail="$(metadata_get "$meta" "kernel_confirmed_fail" || printf '0')"

    if ! enforce_kernel_gate "test [${idx}/${#EXPECTED_DOCKER_TESTS[@]}] ${node}" "$stage_prev_end" "$prev_fail"; then
      if [[ "$KERNEL_STATUS" == "FAIL" ]]; then
        metadata_set "$meta" "kernel_confirmed_fail" "1"
        metadata_set "$meta" "test_status" "FAIL"
        metadata_set "$meta" "overall_failed" "1"
        printf '%s\t%s\t%s\t%s\n' "$idx" "$node" "NOT RUN" "0" >> "$results_tsv"
        record_stage_event "$meta" "test" "pre-${idx}" "FAIL" "kernel gate failed"
        return 1
      fi
      metadata_set "$meta" "test_status" "INTERRUPTED"
      record_stage_event "$meta" "test" "pre-${idx}" "UNKNOWN" "snapshot expired mid-suite; completed tests preserved for resume"
      return 2
    fi
    if [[ "$KERNEL_OVERRIDE_USED" == "yes" ]]; then
      metadata_set "$meta" "unknown_override_used" "yes"
    fi
    if [[ -n "$KERNEL_WARNINGS_TEXT" ]]; then
      printf '[%s] (test %s)\n%s\n' "$(utc_now)" "$node" "$KERNEL_WARNINGS_TEXT" >> "${ACTIVE_RUN_DIR}/kernel-warnings.log"
    fi

    if ! check_memory_threshold || ! check_disk_threshold "$REPO_ROOT" "project" "$MIN_DISK_TEST_MIB"; then
      metadata_set "$meta" "test_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "test" "pre-${idx}" "FAIL" "resource check failed"
      return 1
    fi
    if ! docker info >/dev/null 2>&1; then
      log_status "Docker daemon" "FAIL" "Daemon unavailable before test ${idx}: ${node}"
      metadata_set "$meta" "test_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "test" "pre-${idx}" "FAIL" "docker daemon unavailable"
      return 1
    fi

    log_info "Running [${idx}/${#EXPECTED_DOCKER_TESTS[@]}] ${node} (timeout ${TEST_TIMEOUT_SECONDS}s)..."
    local per_test_log="${ACTIVE_RUN_DIR}/test-${idx}.log"
    local junit_xml="${ACTIVE_RUN_DIR}/junit-${idx}.xml"
    local hb_file="${ACTIVE_RUN_DIR}/heartbeat-test-${idx}.log"
    start_heartbeat "$hb_file" "test:${idx}:${node}"

    local t0 t1 dur rc=0
    t0="$(epoch_now)"
    (
      cd "$REPO_ROOT" && \
        timeout --signal=TERM --kill-after=15 "${TEST_TIMEOUT_SECONDS}s" \
        env MESH_REQUIRE_DOCKER=1 MESH_DOCKER_TEST_MEM_MB=1024 UV_PYTHON_DOWNLOADS=never \
        "$UV_BIN" run --offline --frozen --no-sync pytest -m docker --junitxml="$junit_xml" -v "$node"
    ) >"$per_test_log" 2>&1 || rc=$?
    t1="$(epoch_now)"
    dur=$((t1 - t0))
    stop_heartbeat
    metadata_set "$meta" "last_heavy_end_epoch" "$t1"

    {
      printf '=== [%s] TEST [%d/%d] %s ===\n' "$(utc_now)" "$idx" "${#EXPECTED_DOCKER_TESTS[@]}" "$node"
      cat "$per_test_log"
    } >> "$tests_log"

    summarize_heartbeat "$hb_file" "test:${idx}:${node}" >> "${ACTIVE_RUN_DIR}/heartbeat-summary.log"

    local junit_out="" junit_rc=0
    junit_out="$(verify_junit_single_test "$junit_xml" "$node" "$per_test_log" 2>&1)" || junit_rc=$?

    local cleanup_rc=0
    check_leftover_mesh_docker_resources "$cleanup_log" || cleanup_rc=$?
    if [[ "$cleanup_rc" -ne 0 ]]; then
      metadata_set "$meta" "cleanup_status" "FAIL"
    elif [[ "$(metadata_get "$meta" "cleanup_status" || printf 'NOT RUN')" != "FAIL" ]]; then
      metadata_set "$meta" "cleanup_status" "PASS"
    fi

    if [[ "$rc" -ne 0 ]] || [[ "$junit_rc" -ne 0 ]] || [[ "$cleanup_rc" -ne 0 ]]; then
      local status_str="FAIL"
      if [[ "$rc" -eq 124 ]] || [[ "$rc" -eq 137 ]]; then status_str="FAIL (TIMEOUT)"; fi
      printf '%s\t%s\t%s\t%s\n' "$idx" "$node" "$status_str" "$dur" >> "$results_tsv"
      metadata_set "$meta" "test_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      metadata_set "$meta" "executed_test_count" "$idx"
      metadata_set "$meta" "passed_test_count" "$passed"
      record_stage_event "$meta" "test" "end-${idx}" "FAIL" "node=${node} rc=${rc} junit=${junit_out} cleanup_rc=${cleanup_rc}"
      log_status "Test [${idx}/${#EXPECTED_DOCKER_TESTS[@]}]" "FAIL" "${node} (rc=${rc}, ${junit_out}, ${dur}s)"
      return 1
    fi

    passed=$((passed + 1))
    printf '%s\t%s\t%s\t%s\n' "$idx" "$node" "PASS" "$dur" >> "$results_tsv"
    metadata_set "$meta" "executed_test_count" "$idx"
    metadata_set "$meta" "passed_test_count" "$passed"
    log_status "Test [${idx}/${#EXPECTED_DOCKER_TESTS[@]}]" "PASS" "${node} (${dur}s)"

    if ! check_post_op_live_kernel "test:${idx}"; then
      metadata_set "$meta" "kernel_confirmed_fail" "1"
      metadata_set "$meta" "test_status" "FAIL"
      metadata_set "$meta" "overall_failed" "1"
      record_stage_event "$meta" "test" "post-${idx}" "FAIL" "post-test kernel stall detected"
      return 1
    fi
  done

  metadata_set "$meta" "test_status" "PASS"
  metadata_set "$meta" "finalized" "1"
  record_stage_event "$meta" "test" "end" "PASS" "passed=${passed}/${#EXPECTED_DOCKER_TESTS[@]}"
  log_status "Docker Test Suite" "PASS" "All ${passed}/${#EXPECTED_DOCKER_TESTS[@]} Docker-marked tests passed sequentially."
  printf 'Next step: bash docker/vm/mesh-vm.sh report\n'
  return 0
}

cmd_report() {
  print_stage_banner "report (Markdown evidence summary)"

  if is_dry_run; then
    log_dry "Would locate run directory under ${REPORTS_BASE} (or MESH_VM_RUN_DIR)."
    log_dry "Would read run-metadata.txt, stage-history.log, build/smoke/tests/cleanup/heartbeat logs without contacting Docker."
    log_dry "Would write \$RUN_DIR/report.md summarizing all 34 required sections and honest PASS/WARN/FAIL/UNKNOWN/NOT RUN/NOT COVERED/INTERRUPTED statuses."
    return 0
  fi

  local run_dir=""
  if ! run_dir="$(find_latest_run_dir)"; then
    log_status "Report" "FAIL" "No run directory found under ${REPORTS_BASE}. Run setup/build/smoke/test inside the VM first."
    return 1
  fi
  local meta="${run_dir}/run-metadata.txt"
  local report_path="${run_dir}/report.md"

  local cur_boot orig_boot reboot_note
  cur_boot="$(read_boot_id)"
  orig_boot="$(metadata_get "$meta" "boot_id" || printf 'unknown')"
  reboot_note="$(metadata_get "$meta" "reboot_detected" || printf 'none')"
  if [[ "$orig_boot" != "unknown" ]] && [[ "$orig_boot" != "$cur_boot" ]] && [[ "$reboot_note" == "none" ]]; then
    reboot_note="yes (${orig_boot} -> ${cur_boot})"
  fi

  local setup_s build_s smoke_s test_s cleanup_s overall_failed passed_cnt k_fail
  setup_s="$(metadata_get "$meta" "setup_status" || printf 'NOT RUN')"
  build_s="$(metadata_get "$meta" "build_status" || printf 'NOT RUN')"
  smoke_s="$(metadata_get "$meta" "smoke_status" || printf 'NOT RUN')"
  test_s="$(metadata_get "$meta" "test_status" || printf 'NOT RUN')"
  cleanup_s="$(metadata_get "$meta" "cleanup_status" || printf 'NOT RUN')"
  overall_failed="$(metadata_get "$meta" "overall_failed" || printf '0')"
  passed_cnt="$(metadata_get "$meta" "passed_test_count" || printf '0')"
  k_fail="$(metadata_get "$meta" "kernel_confirmed_fail" || printf '0')"

  local final_status="NOT RUN"
  if [[ "$overall_failed" == "1" ]] || [[ "$k_fail" == "1" ]] || [[ "$setup_s" == "FAIL" ]] || [[ "$build_s" == "FAIL"* ]] || [[ "$smoke_s" == "FAIL"* ]] || [[ "$test_s" == "FAIL"* ]] || [[ "$cleanup_s" == "FAIL" ]]; then
    final_status="FAIL"
  elif [[ "$reboot_note" != "none" ]] && [[ "$test_s" != "PASS" ]]; then
    final_status="INTERRUPTED"
  elif [[ "$setup_s" == "RUNNING" ]] || [[ "$build_s" == "RUNNING" ]] || [[ "$smoke_s" == "RUNNING" ]] || [[ "$test_s" == "RUNNING" ]] || [[ "$build_s" == "INTERRUPTED" ]] || [[ "$test_s" == "INTERRUPTED" ]]; then
    final_status="INTERRUPTED"
  elif [[ "$setup_s" == "PASS" ]] && [[ "$build_s" == "PASS" ]] && [[ "$smoke_s" == "PASS" ]] && [[ "$test_s" == "PASS" ]] && [[ "$cleanup_s" == "PASS" ]] && [[ "$passed_cnt" == "${#EXPECTED_DOCKER_TESTS[@]}" ]] && [[ "$k_fail" == "0" ]]; then
    if [[ "$(metadata_get "$meta" "unknown_override_used" || printf 'no')" == "yes" ]]; then
      final_status="WARN"
    else
      final_status="PASS"
    fi
  elif [[ "$setup_s" == "PASS" ]] || [[ "$build_s" == "PASS" ]] || [[ "$smoke_s" == "PASS" ]]; then
    final_status="WARN (incomplete sequence)"
  fi

  {
    printf '# Mesh Stage 2 VM Verification Report\n\n'
    printf -- '- **Run ID**: `%s`\n' "$(metadata_get "$meta" "run_id" || basename "$run_dir")"
    printf -- '- **Report Generated (UTC)**: `%s`\n' "$(utc_now)"
    printf -- '- **Final Overall Status**: **%s**\n' "$final_status"
    printf -- '- **Project Root / Revision**: `%s` (`%s`)\n\n' \
      "$(metadata_get "$meta" "repo_root" || printf '%s' "$REPO_ROOT")" \
      "$(metadata_get "$meta" "repo_revision" || printf 'unknown')"

    printf '## Environment & System\n'
    printf -- '- **OS**: %s\n' "$(metadata_get "$meta" "os_pretty" || read_os_pretty)"
    printf -- '- **Kernel**: `%s`\n' "$(metadata_get "$meta" "kernel_version" || uname -srm)"
    printf -- '- **CPUs**: %s\n' "$(metadata_get "$meta" "cpu_count" || printf 'unknown')"
    printf -- '- **Total RAM**: %s MiB (current MemAvailable: %s MiB)\n' \
      "$(metadata_get "$meta" "mem_total_mib" || printf '?')" "$(read_mem_available_mib)"
    printf -- '- **Project Disk Free**: %s MiB\n' "$(read_disk_free_mib "$REPO_ROOT")"
    printf -- '- **Run Boot ID**: `%s` | **Current Boot ID**: `%s`\n' "$orig_boot" "$cur_boot"
    printf -- '- **Reboot Detected Between Stages**: %s\n' "$reboot_note"
    printf -- '- **Uptime at Run Start**: %ss | **Current Uptime**: %s\n\n' \
      "$(metadata_get "$meta" "created_uptime_s" || printf '?')" "$(format_uptime_human)"

    printf '## Tooling & Rootless Docker\n'
    printf -- '- **uv**: %s\n' "$(metadata_get "$meta" "uv_version" || printf 'NOT RECORDED')"
    printf -- '- **Python**: %s\n' "$(metadata_get "$meta" "python_version" || printf 'NOT RECORDED')"
    printf -- '- **Docker SDK**: %s (ping: %s)\n' \
      "$(metadata_get "$meta" "docker_sdk_version" || printf 'NOT RECORDED')" \
      "$(metadata_get "$meta" "sdk_ping_verified" || printf 'NOT RUN')"
    printf -- '- **Docker CLI / Server**: %s / %s\n' \
      "$(metadata_get "$meta" "docker_cli_version" || printf 'NOT RECORDED')" \
      "$(metadata_get "$meta" "docker_server_version" || printf 'NOT RECORDED')"
    printf -- '- **Rootless Verified**: %s | **Cgroup v2 Config Verified**: %s\n\n' \
      "$(metadata_get "$meta" "rootless_verified" || printf 'NOT RUN')" \
      "$(metadata_get "$meta" "cgroup_verified" || printf 'NOT RUN')"

    printf '## Stage Results\n'
    printf '| Stage | Status | Details |\n|---|---|---|\n'
    printf '| Setup (`uv sync --frozen`) | %s | duration=%ss |\n' "$setup_s" "$(metadata_get "$meta" "setup_duration_s" || printf 'N/A')"
    printf '| Build (4 images) | %s | timeout=%ss |\n' "$build_s" "$(metadata_get "$meta" "build_timeout_s" || printf 'N/A')"
    printf '| Preliminary Smoke Gate | %s | duration=%ss |\n' "$smoke_s" "$(metadata_get "$meta" "smoke_duration_s" || printf 'N/A')"
    printf '| Full Docker Suite (14 tests) | %s | passed=%s/%s |\n' \
      "$test_s" "$(metadata_get "$meta" "passed_test_count" || printf '0')" "${#EXPECTED_DOCKER_TESTS[@]}"
    printf '| Resource Cleanup | %s | label=mesh.job_id & mesh-phase-b-* |\n\n' "$cleanup_s"

    printf '## Image Builds\n'
    local i tag id dur res
    for i in 1 2 3 4; do
      tag="$(metadata_get "$meta" "build_img_${i}_tag" || printf 'image-%d' "$i")"
      id="$(metadata_get "$meta" "build_img_${i}_id" || printf 'N/A')"
      dur="$(metadata_get "$meta" "build_img_${i}_duration_s" || printf 'N/A')"
      res="$(metadata_get "$meta" "build_img_${i}_result" || printf 'NOT RUN')"
      printf -- '- `%s`: %s (id=`%s`, duration=%ss)\n' "$tag" "$res" "$id" "$dur"
    done
    printf '\n'

    printf '## Docker Test Inventory (14 Expected)\n'
    if [[ -f "${run_dir}/test-results.tsv" ]] && [[ -s "${run_dir}/test-results.tsv" ]]; then
      printf '| # | Test Node ID | Status | Duration |\n|---|---|---|---|\n'
      while IFS=$'\t' read -r tid tnode tst tdur; do
        printf '| %s | `%s` | %s | %ss |\n' "$tid" "$tnode" "$tst" "$tdur"
      done < "${run_dir}/test-results.tsv"
      local exec_cnt
      exec_cnt="$(wc -l < "${run_dir}/test-results.tsv" | tr -d '[:space:]')"
      if [[ "$exec_cnt" -lt "${#EXPECTED_DOCKER_TESTS[@]}" ]]; then
        local rem=$((exec_cnt + 1))
        while [[ "$rem" -le "${#EXPECTED_DOCKER_TESTS[@]}" ]]; do
          printf '| %s | `%s` | NOT RUN | N/A |\n' "$rem" "${EXPECTED_DOCKER_TESTS[$((rem - 1))]}"
          rem=$((rem + 1))
        done
      fi
    else
      local idx=0
      for node in "${EXPECTED_DOCKER_TESTS[@]}"; do
        idx=$((idx + 1))
        printf -- '- [%d] `%s`: NOT RUN\n' "$idx" "$node"
      done
    fi
    printf '\n'

    printf '## Kernel Stability & Heartbeat\n'
    printf -- '- **Last Kernel Status**: %s\n' "$(metadata_get "$meta" "last_kernel_status" || printf 'UNKNOWN')"
    printf -- '- **Kernel Log Access Method**: %s\n' "$(metadata_get "$meta" "last_kernel_source" || printf 'unavailable')"
    printf -- '- **Snapshot Freshness**: %s\n' "$(metadata_get "$meta" "last_kernel_snapshot_age" || printf 'N/A')"
    printf -- '- **Stage Kernel Modes**: build=`%s` | smoke=`%s` | test=`%s`\n' \
      "$(metadata_get "$meta" "build_kernel_mode" || printf 'NOT RUN')" \
      "$(metadata_get "$meta" "smoke_kernel_mode" || printf 'NOT RUN')" \
      "$(metadata_get "$meta" "test_kernel_mode" || printf 'NOT RUN')"
    printf -- '- **Unknown-Kernel Override Used**: %s\n' "$(metadata_get "$meta" "unknown_override_used" || printf 'no')"
    printf -- '- **Confirmed Boot Stall Failure**: %s\n' "$k_fail"
    printf -- '- **Configured Timeouts**: build=%ss, test=%ss\n' \
      "$(metadata_get "$meta" "build_timeout_s" || printf '%s' "$DEFAULT_BUILD_TIMEOUT_SECONDS")" \
      "$(metadata_get "$meta" "test_timeout_s" || printf '%s' "$DEFAULT_TEST_TIMEOUT_SECONDS")"
    printf '### Stage & Kernel History\n'
    if [[ -f "${run_dir}/stage-history.log" ]]; then
      printf '```text\n'
      cat "${run_dir}/stage-history.log"
      printf '```\n'
    else
      printf 'NOT RUN\n'
    fi
    printf '### Heartbeat Summary\n'
    if [[ -f "${run_dir}/heartbeat-summary.log" ]] && [[ -s "${run_dir}/heartbeat-summary.log" ]]; then
      printf '```text\n'
      cat "${run_dir}/heartbeat-summary.log"
      printf '```\n'
    elif ls -1 "${run_dir}"/heartbeat-*.log >/dev/null 2>&1; then
      printf '```text\n'
      local hbf
      for hbf in "${run_dir}"/heartbeat-*.log; do
        [[ "$(basename "$hbf")" == "heartbeat-summary.log" ]] && continue
        summarize_heartbeat "$hbf" "$(basename "$hbf" .log)"
      done
      printf '```\n'
    else
      printf 'INSUFFICIENT_DATA (no heartbeat logs recorded)\n'
    fi
    printf '### Kernel Warnings\n'
    if [[ -f "${run_dir}/kernel-warnings.log" ]] && [[ -s "${run_dir}/kernel-warnings.log" ]]; then
      printf '```text\n'
      cat "${run_dir}/kernel-warnings.log"
      printf '```\n'
    else
      printf 'None recorded.\n'
    fi
    printf '\n'

    printf '## Coverage Limitation (Important)\n'
    printf -- '- **Real Phase A dependency installation through the allowlisted egress proxy**: **NOT COVERED** by the 14 existing Docker-marked tests (all 11 toy repos used in these tests have no dependency manifest and run with `strategy="none"`). Passing all 14 tests does not prove PyPI/allowlist proxy package installation in Phase A.\n\n'

    printf '## VM-Only Verification Checklist\n'
    printf -- '- [%s] `setup`: `uv sync --frozen` + SDK ping\n' "$( [[ "$setup_s" == "PASS" ]] && printf 'x' || printf ' ' )"
    printf -- '- [%s] `build`: 4 images built sequentially\n' "$( [[ "$build_s" == "PASS" ]] && printf 'x' || printf ' ' )"
    printf -- '- [%s] `smoke`: Benign smoke test passed & cleaned up\n' "$( [[ "$smoke_s" == "PASS" ]] && printf 'x' || printf ' ' )"
    printf -- '- [%s] `test`: All 14 Docker-marked tests passed & cleaned up\n' "$( [[ "$test_s" == "PASS" ]] && printf 'x' || printf ' ' )"
    printf -- '- [ ] Future task: Real Phase A dependency install through egress proxy\n'
  } > "$report_path"

  chmod 600 "$report_path" 2>/dev/null || true
  log_status "Report" "PASS" "Generated ${report_path} (overall=${final_status})"
  return 0
}

# ---------------------------------------------------------------------------
# CLI dispatch
# ---------------------------------------------------------------------------

main() {
  if [[ $# -eq 0 ]]; then
    cmd_help
    return 2
  fi
  local cmd="$1"
  shift
  if [[ $# -gt 0 ]]; then
    printf '[FAIL] Unexpected extra arguments: %s\n' "$*" >&2
    cmd_help >&2
    return 2
  fi

  case "$cmd" in
    check)  cmd_check ;;
    setup)  cmd_setup ;;
    build)  cmd_build ;;
    smoke)  cmd_smoke ;;
    test)   cmd_test ;;
    report) cmd_report ;;
    help|-h|--help) cmd_help ;;
    *)
      printf '[FAIL] Unknown command: %s\n' "$cmd" >&2
      cmd_help >&2
      return 2
      ;;
  esac
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
