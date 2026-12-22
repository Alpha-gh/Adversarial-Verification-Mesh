#!/usr/bin/env bash
# Stage 2 · Docker verification automation · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b
# Offline test suite for docker/vm/mesh-vm.sh (safe for WSL; zero Docker/network/sudo).

set -u
set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd -P)"
MESH_VM_SH="${SCRIPT_DIR}/mesh-vm.sh"

TMP_ROOT="$(mktemp -d)"
cleanup_tmp() {
  rm -rf "$TMP_ROOT"
}
trap cleanup_tmp EXIT INT TERM

STUB_BIN="${TMP_ROOT}/stub-bin"
SENTINEL_LOG="${TMP_ROOT}/forbidden-cmd-called.log"
mkdir -p "$STUB_BIN"

# Sentinel stubs that fail immediately if live Docker/uv/pytest/kernel commands are invoked
for cmd_name in docker uv pytest journalctl dmesg systemctl sudo; do
  cat > "${STUB_BIN}/${cmd_name}" <<EOF
#!/usr/bin/env bash
printf 'FORBIDDEN_CALL:%s:%s\n' "${cmd_name}" "\$*" >> "${SENTINEL_LOG}"
exit 99
EOF
  chmod +x "${STUB_BIN}/${cmd_name}"
done

PASS_COUNT=0
FAIL_COUNT=0

assert_pass() {
  local name="$1"
  PASS_COUNT=$((PASS_COUNT + 1))
  printf '[PASS] %s\n' "$name"
}

assert_fail() {
  local name="$1"
  local detail="${2:-}"
  FAIL_COUNT=$((FAIL_COUNT + 1))
  printf '[FAIL] %s%s\n' "$name" "${detail:+: $detail}" >&2
}

assert_contains() {
  local haystack="$1"
  local needle="$2"
  local label="$3"
  if printf '%s' "$haystack" | grep -qF -- "$needle"; then
    assert_pass "$label"
  else
    assert_fail "$label" "expected substring '$needle' in: $haystack"
  fi
}

assert_not_contains() {
  local haystack="$1"
  local needle="$2"
  local label="$3"
  if printf '%s' "$haystack" | grep -qF -- "$needle"; then
    assert_fail "$label" "unexpected substring '$needle'"
  else
    assert_pass "$label"
  fi
}

assert_no_sentinel_calls() {
  local label="$1"
  if [[ -s "$SENTINEL_LOG" ]]; then
    assert_fail "$label" "forbidden command invoked: $(cat "$SENTINEL_LOG")"
    : > "$SENTINEL_LOG"
  else
    assert_pass "$label"
  fi
}

# 1. Bash syntax
if bash -n "$MESH_VM_SH"; then
  assert_pass "bash -n mesh-vm.sh"
else
  assert_fail "bash -n mesh-vm.sh"
fi

if bash -n "${SCRIPT_DIR}/test-dry-run.sh"; then
  assert_pass "bash -n test-dry-run.sh"
else
  assert_fail "bash -n test-dry-run.sh"
fi

ISO_HOME="${TMP_ROOT}/iso-home"
mkdir -p "$ISO_HOME"

# 2. Help & argument handling
out=""
rc=0
out="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" bash "$MESH_VM_SH" help 2>&1)" || rc=$?
[[ "$rc" -eq 0 ]] && assert_pass "help exits 0" || assert_fail "help exits 0" "rc=$rc"
assert_contains "$out" "check" "help lists check"
assert_contains "$out" "setup" "help lists setup"
assert_contains "$out" "build" "help lists build"
assert_contains "$out" "smoke" "help lists smoke"
assert_contains "$out" "test" "help lists test"
assert_contains "$out" "report" "help lists report"

rc=0
out="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" bash "$MESH_VM_SH" 2>&1)" || rc=$?
[[ "$rc" -ne 0 ]] && assert_pass "missing command exits non-zero" || assert_fail "missing command exits non-zero"

for bad_cmd in unknown-cmd all; do
  rc=0
  out="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" bash "$MESH_VM_SH" "$bad_cmd" 2>&1)" || rc=$?
  [[ "$rc" -ne 0 ]] && assert_pass "invalid command '$bad_cmd' rejected" || assert_fail "invalid command '$bad_cmd' rejected"
done

rc=0
out="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" bash "$MESH_VM_SH" check extra-arg 2>&1)" || rc=$?
[[ "$rc" -ne 0 ]] && assert_pass "extra argument rejected" || assert_fail "extra argument rejected"

# 3. Dry-run checks for all 6 commands
for cmd in check setup build smoke test report; do
  rc=0
  out="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 bash "$MESH_VM_SH" "$cmd" 2>&1)" || rc=$?
  [[ "$rc" -eq 0 ]] && assert_pass "dry-run '$cmd' exits 0" || assert_fail "dry-run '$cmd' exits 0" "rc=$rc"
  assert_contains "$out" "[DRY RUN]" "dry-run '$cmd' labelled [DRY RUN]"
done

assert_no_sentinel_calls "dry-run commands never invoke docker/uv/pytest/journalctl/dmesg/systemctl/sudo"

if [[ ! -d "${ISO_HOME}/mesh-reports" ]]; then
  assert_pass "dry-run creates zero reports in \$HOME/mesh-reports"
else
  assert_fail "dry-run creates zero reports in \$HOME/mesh-reports"
fi

# Verify dry-run printed expected commands, images, and test nodes
setup_dry="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 bash "$MESH_VM_SH" setup 2>&1)"
assert_contains "$setup_dry" "sync --frozen" "setup dry-run prints uv sync --frozen"

build_dry="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 bash "$MESH_VM_SH" build 2>&1)"
assert_contains "$build_dry" "mesh/sandbox-py310:latest" "build dry-run includes py310"
assert_contains "$build_dry" "mesh/sandbox-py311:latest" "build dry-run includes py311"
assert_contains "$build_dry" "mesh/sandbox-py312:latest" "build dry-run includes py312"
assert_contains "$build_dry" "mesh/egress-proxy:latest" "build dry-run includes egress-proxy"
assert_contains "$build_dry" "docker/Dockerfile.py311" "build dry-run includes Dockerfile.py311"
assert_contains "$build_dry" "docker/egress-proxy/Dockerfile" "build dry-run includes egress-proxy Dockerfile"

smoke_dry="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 bash "$MESH_VM_SH" smoke 2>&1)"
assert_contains "$smoke_dry" "MESH_REQUIRE_DOCKER=1" "smoke dry-run prints MESH_REQUIRE_DOCKER=1"
assert_contains "$smoke_dry" "MESH_DOCKER_TEST_MEM_MB=1024" "smoke dry-run prints MESH_DOCKER_TEST_MEM_MB=1024"
assert_contains "$smoke_dry" "-m docker" "smoke dry-run passes -m docker"
assert_contains "$smoke_dry" "tests/stage2/test_sandbox_docker.py::test_docker_toy_noreqs_sandbox_smoke" "smoke dry-run prints exact smoke node ID"

test_dry="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 bash "$MESH_VM_SH" test 2>&1)"
assert_contains "$test_dry" "14 expected Docker-marked tests" "test dry-run states 14 expected tests"
assert_contains "$test_dry" "[14/14]" "test dry-run sequences 14/14"
assert_contains "$test_dry" "test_docker_private_dataset_verdict" "test dry-run includes final redteam node"
assert_contains "$test_dry" "-m docker" "test dry-run passes -m docker"

# 4. Non-1 MESH_VM_DRY_RUN must NOT enable dry-run; WSL live guard must block
if grep -qiE 'microsoft|wsl' /proc/sys/kernel/osrelease /proc/version 2>/dev/null || [[ -n "${WSL_DISTRO_NAME:-}" ]] || [[ -n "${WSL_INTEROP:-}" ]]; then
  for cmd in check setup build smoke test; do
    rc=0
    out="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=true bash "$MESH_VM_SH" "$cmd" 2>&1)" || rc=$?
    [[ "$rc" -ne 0 ]] && assert_pass "WSL guard blocks live '$cmd' (MESH_VM_DRY_RUN=true)" || assert_fail "WSL guard blocks live '$cmd'"
    assert_contains "$out" "WSL" "WSL guard explains WSL block for '$cmd'"
  done
  assert_no_sentinel_calls "WSL guard blocks before invoking any stubbed tool"
else
  assert_pass "WSL guard check skipped (not running inside WSL)"
fi

# 5. MESH_VM_ACCEPT_UNKNOWN_KERNEL exact "1" check
ov_yes="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 bash "$MESH_VM_SH" build 2>&1)"
assert_contains "$ov_yes" "MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 enabled" "exact MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 enables override"

for bad_ov in 0 true yes; do
  ov_no="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 MESH_VM_ACCEPT_UNKNOWN_KERNEL="$bad_ov" bash "$MESH_VM_SH" build 2>&1)"
  assert_contains "$ov_no" "ignored" "MESH_VM_ACCEPT_UNKNOWN_KERNEL=${bad_ov} is ignored"
done

# 6. Invalid timeout checks
for bad_t in 0 -1 abc ""; do
  rc=0
  out="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 MESH_VM_BUILD_TIMEOUT_SECONDS="$bad_t" bash "$MESH_VM_SH" build 2>&1)" || rc=$?
  [[ "$rc" -ne 0 ]] && assert_pass "invalid MESH_VM_BUILD_TIMEOUT_SECONDS='${bad_t}' rejected" || assert_fail "invalid build timeout '${bad_t}' rejected"
done

for bad_t in 0 -10 xyz ""; do
  rc=0
  out="$(HOME="$ISO_HOME" PATH="${STUB_BIN}:$PATH" MESH_VM_DRY_RUN=1 MESH_VM_TEST_TIMEOUT_SECONDS="$bad_t" bash "$MESH_VM_SH" test 2>&1)" || rc=$?
  [[ "$rc" -ne 0 ]] && assert_pass "invalid MESH_VM_TEST_TIMEOUT_SECONDS='${bad_t}' rejected" || assert_fail "invalid test timeout '${bad_t}' rejected"
done

# 7. Sourced unit tests for kernel snapshot, stall scan, redaction, heartbeat, JUnit & report
JX_OK="${TMP_ROOT}/junit-ok.xml"
cat > "$JX_OK" <<'XML'
<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="1"><testcase classname="tests.stage2.test_sandbox_docker" name="test_docker_toy_noreqs_sandbox_smoke" time="1.23"/></testsuite></testsuites>
XML

JX_SKIP="${TMP_ROOT}/junit-skip.xml"
cat > "$JX_SKIP" <<'XML'
<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="1"><testcase classname="tests.stage2.test_sandbox_docker" name="test_docker_toy_noreqs_sandbox_smoke" time="0.01"><skipped message="Docker unavailable"/></testcase></testsuites>
XML

UNIT_RESULTS="${TMP_ROOT}/unit-results.txt"
(
  export HOME="$ISO_HOME"
  # shellcheck source=/dev/null
  source "$MESH_VM_SH"

  red="$(redact_text 'https://user:s3cr3t@docker.example.com/v1?token=abc123 password=xyz')"
  [[ "$red" != *"s3cr3t"* && "$red" != *"abc123"* && "$red" != *"xyz"* ]] && echo "PASS|redact_text" || echo "FAIL|redact_text"
  scan_kernel_text "[Mon Dec 21 00:01:00 2026] vmwgfx 0000:00:02.0: [drm] *ERROR* unsupported hypervisor" && echo "PASS|vmwgfx_not_fail" || echo "FAIL|vmwgfx_not_fail"
  scan_kernel_text "[Mon Dec 21 00:01:30 2026] Memory cgroup out of memory: Killed process 42 (python)" && [[ "$KERNEL_WARNINGS_TEXT" == *"Memory cgroup"* ]] && echo "PASS|cgroup_oom_warn_only" || echo "FAIL|cgroup_oom_warn_only"
  ! scan_kernel_text "[Mon Dec 21 00:01:45 2026] Out of memory: Killed process 1234 (dockerd) total-vm:4096000kB" && echo "PASS|host_oom_detected" || echo "FAIL|host_oom_detected"
  ! scan_kernel_text "[Mon Dec 21 00:02:00 2026] watchdog: BUG: soft lockup - CPU#0 stuck for 136s! [dockerd:1234]" && echo "PASS|soft_lockup_detected" || echo "FAIL|soft_lockup_detected"
  ! scan_kernel_text "[Mon Dec 21 00:03:00 2026] rcu: INFO: rcu_preempt detected stalls on CPUs/tasks:" && echo "PASS|rcu_stall_detected" || echo "FAIL|rcu_stall_detected"

  SNAP="${TMP_ROOT}/snap2.log"
  SYM="${TMP_ROOT}/snap2-link.log"
  : > "$SNAP"
  ! validate_kernel_snapshot_file "$SNAP" 0 >/dev/null 2>&1 && echo "PASS|empty_snap" || echo "FAIL|empty_snap"
  printf '[Mon Dec 21 00:01:00 2026] Linux version 6.8.0-generic\n' > "$SNAP"
  ln -sf "$SNAP" "$SYM"
  ! validate_kernel_snapshot_file "$SYM" 0 >/dev/null 2>&1 && echo "PASS|symlink_snap" || echo "FAIL|symlink_snap"
  printf 'not kernel\n' > "${TMP_ROOT}/bad2.log"
  ! validate_kernel_snapshot_file "${TMP_ROOT}/bad2.log" 0 >/dev/null 2>&1 && echo "PASS|invalid_snap" || echo "FAIL|invalid_snap"
  touch "$SNAP"
  msg="$(validate_kernel_snapshot_file "$SNAP" 0)"
  [[ "$msg" == *"NOT continuous monitoring"* ]] && echo "PASS|fresh_snap" || echo "FAIL|fresh_snap"
  now_e="$(date -u +%s)"
  rc_heavy=0; validate_kernel_snapshot_file "$SNAP" "$now_e" >/dev/null 2>&1 || rc_heavy=$?
  [[ "$rc_heavy" -eq 2 ]] && echo "PASS|stale_after_heavy" || echo "FAIL|stale_after_heavy"
  touch -d "1970-01-02 00:00:00 UTC" "$SNAP"
  rc_old=0; validate_kernel_snapshot_file "$SNAP" 0 >/dev/null 2>&1 || rc_old=$?
  [[ "$rc_old" -eq 1 ]] && echo "PASS|prev_boot_snap" || echo "FAIL|prev_boot_snap"
  rc_cf=0; MESH_VM_ACCEPT_UNKNOWN_KERNEL=1 assess_kernel_health 0 1 >/dev/null 2>&1 || rc_cf=$?
  [[ "$rc_cf" -eq 1 && "$KERNEL_STATUS" == "FAIL" ]] && echo "PASS|confirmed_fail_immutable" || echo "FAIL|confirmed_fail_immutable"

  # Restricted live kernel log mocks (exit codes preserved)
  MOCK_KBIN="${TMP_ROOT}/mock-kbin"
  mkdir -p "$MOCK_KBIN"
  cat > "${MOCK_KBIN}/journalctl" <<'EOF'
#!/usr/bin/env bash
echo "Hint: You are currently not seeing messages from other users and the system."
echo "-- No entries --"
exit 0
EOF
  cat > "${MOCK_KBIN}/dmesg" <<'EOF'
#!/usr/bin/env bash
echo "dmesg: read kernel buffer failed: Operation not permitted" >&2
exit 1
EOF
  chmod +x "${MOCK_KBIN}/journalctl" "${MOCK_KBIN}/dmesg"

  (
    PATH="${MOCK_KBIN}:$PATH"
    rm -f "$KERNEL_SNAPSHOT_PATH"
    rc_k=0; k_out=""
    assess_kernel_health 0 0 >"${TMP_ROOT}/k_out.txt" 2>&1 || rc_k=$?
    k_out="$(cat "${TMP_ROOT}/k_out.txt")"
    [[ "$rc_k" -eq 2 && "$KERNEL_STATUS" == "UNKNOWN" && "$k_out" == *"sudo dmesg -T > ~/kernel-now.log"* ]] && echo "PASS|restricted_logs_unknown" || echo "FAIL|restricted_logs_unknown"
  )

  # dmesg fallback when journalctl fails non-zero and dmesg succeeds
  cat > "${MOCK_KBIN}/journalctl" <<'EOF'
#!/usr/bin/env bash
echo "Insufficient permissions" >&2
exit 1
EOF
  cat > "${MOCK_KBIN}/dmesg" <<'EOF'
#!/usr/bin/env bash
echo "[Mon Dec 21 00:01:00 2026] Linux version 6.8.0-generic"
exit 0
EOF
  (
    PATH="${MOCK_KBIN}:$PATH"
    rc_d=0
    assess_kernel_health 0 0 >"${TMP_ROOT}/k_d_out.txt" 2>&1 || rc_d=$?
    [[ "$rc_d" -eq 0 && "$KERNEL_SOURCE" == "live: dmesg" ]] && echo "PASS|dmesg_fallback_pass" || echo "FAIL|dmesg_fallback_pass"
  )

  # Heartbeat start + fast stop/reap
  HB="${TMP_ROOT}/hb2.log"
  printf '2026-12-21T00:00:00Z\t1000\t10.0\top\n' > "$HB"
  [[ "$(summarize_heartbeat "$HB" "op1")" == *"INSUFFICIENT_DATA"* ]] && echo "PASS|hb_insufficient" || echo "FAIL|hb_insufficient"
  printf '2026-12-21T00:00:05Z\t1005\t15.0\top\n2026-12-21T00:00:35Z\t1035\t45.0\top\n' >> "$HB"
  [[ "$(summarize_heartbeat "$HB" "op2")" == *"max_gap=30s"* ]] && echo "PASS|hb_gap_warn" || echo "FAIL|hb_gap_warn"

  HB_LIVE="${TMP_ROOT}/hb-live.log"
  t_hb0="$(date -u +%s)"
  start_heartbeat "$HB_LIVE" "test-hb"
  sleep 1
  hb_pid="$ACTIVE_HEARTBEAT_PID"
  stop_heartbeat
  t_hb1="$(date -u +%s)"
  if [[ -s "$HB_LIVE" ]] && ! kill -0 "$hb_pid" 2>/dev/null && [[ $((t_hb1 - t_hb0)) -lt 4 ]]; then
    echo "PASS|hb_terminated_and_reaped"
  else
    echo "FAIL|hb_terminated_and_reaped"
  fi

  # JUnit + pytest log summary verification (including non-strict xpass rejection)
  VENV_PYTHON="$(command -v python3)"
  if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then VENV_PYTHON="${REPO_ROOT}/.venv/bin/python"; fi
  LOG_PASS="${TMP_ROOT}/pytest-pass.log"
  LOG_XPASS="${TMP_ROOT}/pytest-xpass.log"
  printf 'tests/stage2/test_sandbox_docker.py::test_docker_toy_noreqs_sandbox_smoke PASSED\n============================== 1 passed in 1.23s ===============================\n' > "$LOG_PASS"
  printf 'tests/stage2/test_sandbox_docker.py::test_docker_toy_noreqs_sandbox_smoke XPASS\n============================== 1 xpassed in 0.10s ==============================\n' > "$LOG_XPASS"

  verify_junit_single_test "${TMP_ROOT}/junit-ok.xml" "$SMOKE_NODE_ID" "$LOG_PASS" >/dev/null 2>&1 && echo "PASS|junit_ok_with_log" || echo "FAIL|junit_ok_with_log"
  ! verify_junit_single_test "${TMP_ROOT}/junit-ok.xml" "$SMOKE_NODE_ID" "$LOG_XPASS" >/dev/null 2>&1 && echo "PASS|junit_reject_non_strict_xpass" || echo "FAIL|junit_reject_non_strict_xpass"
  ! verify_junit_single_test "${TMP_ROOT}/junit-skip.xml" "$SMOKE_NODE_ID" "$LOG_PASS" >/dev/null 2>&1 && echo "PASS|junit_reject_skip" || echo "FAIL|junit_reject_skip"
  ! verify_junit_single_test "${TMP_ROOT}/missing-junit.xml" "$SMOKE_NODE_ID" "$LOG_PASS" >/dev/null 2>&1 && echo "PASS|junit_reject_missing" || echo "FAIL|junit_reject_missing"
  ! verify_junit_single_test "${TMP_ROOT}/junit-ok.xml" "tests/stage2/test_sandbox_docker.py::wrong_test" "$LOG_PASS" >/dev/null 2>&1 && echo "PASS|junit_reject_wrong_node" || echo "FAIL|junit_reject_wrong_node"

  # Mocked Docker endpoint + cleanup verification tests
  MOCK_DBIN="${TMP_ROOT}/mock-dbin"
  mkdir -p "$MOCK_DBIN"
  MOCK_RT="${TMP_ROOT}/runtime-dir"
  mkdir -p "$MOCK_RT"
  python3 -c "import socket; s=socket.socket(socket.AF_UNIX); s.bind('${MOCK_RT}/docker.sock')"

  (
    export XDG_RUNTIME_DIR="$MOCK_RT"
    DOCKER_HOST="unix:///var/run/docker.sock" resolve_rootless_docker_endpoint >/dev/null 2>&1 && echo "FAIL|reject_rootful_docker_host" || echo "PASS|reject_rootful_docker_host"
    DOCKER_HOST="tcp://10.0.0.5:2375" resolve_rootless_docker_endpoint >/dev/null 2>&1 && echo "FAIL|reject_remote_docker_host" || echo "PASS|reject_remote_docker_host"
    unset DOCKER_HOST DOCKER_CONTEXT
    resolve_rootless_docker_endpoint >/dev/null 2>&1 && [[ "$RESOLVED_DOCKER_HOST" == "unix://${MOCK_RT}/docker.sock" ]] && echo "PASS|resolve_rootless_sock" || echo "FAIL|resolve_rootless_sock"
  )

  # Cleanup check: failed docker command must FAIL, leftover container must FAIL, clean must PASS
  cat > "${MOCK_DBIN}/docker" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
  chmod +x "${MOCK_DBIN}/docker"
  (
    PATH="${MOCK_DBIN}:$PATH"
    RESOLVED_DOCKER_HOST="unix://${MOCK_RT}/docker.sock"
    check_leftover_mesh_docker_resources "" >/dev/null 2>&1 && echo "PASS|cleanup_clean_pass" || echo "FAIL|cleanup_clean_pass"
  )

  cat > "${MOCK_DBIN}/docker" <<'EOF'
#!/usr/bin/env bash
if [[ "$1" == "ps" ]]; then
  echo "mesh-phase-b-leak (Exited)"
fi
exit 0
EOF
  chmod +x "${MOCK_DBIN}/docker"
  (
    PATH="${MOCK_DBIN}:$PATH"
    RESOLVED_DOCKER_HOST="unix://${MOCK_RT}/docker.sock"
    check_leftover_mesh_docker_resources "" >/dev/null 2>&1 && echo "FAIL|cleanup_leftover_fail" || echo "PASS|cleanup_leftover_fail"
  )

  cat > "${MOCK_DBIN}/docker" <<'EOF'
#!/usr/bin/env bash
if [[ "$1" == "images" ]]; then
  exit 1
fi
exit 0
EOF
  chmod +x "${MOCK_DBIN}/docker"
  (
    PATH="${MOCK_DBIN}:$PATH"
    RESOLVED_DOCKER_HOST="unix://${MOCK_RT}/docker.sock"
    check_leftover_mesh_docker_resources "" >/dev/null 2>&1 && echo "FAIL|cleanup_query_err_fail" || echo "PASS|cleanup_query_err_fail"
  )

  # Missing 'rootless' SecurityOptions must FAIL verify_docker_daemon_and_cgroups
  cat > "${MOCK_DBIN}/docker" <<'EOF'
#!/usr/bin/env bash
case "$1" in
  context) echo "rootless" ;;
  version) echo "29.10.2" ;;
  info) echo "[seccomp]|systemd|2|/tmp/docker-root" ;;
esac
exit 0
EOF
  chmod +x "${MOCK_DBIN}/docker"
  (
    PATH="${MOCK_DBIN}:$PATH"
    export XDG_RUNTIME_DIR="$MOCK_RT"
    unset DOCKER_HOST DOCKER_CONTEXT
    verify_docker_daemon_and_cgroups 0 >/dev/null 2>&1 && echo "FAIL|reject_non_rootless_secopts" || echo "PASS|reject_non_rootless_secopts"
  )
) > "$UNIT_RESULTS"

while IFS='|' read -r st nm; do
  if [[ "$st" == "PASS" ]]; then
    assert_pass "unit:${nm}"
  else
    assert_fail "unit:${nm}"
  fi
done < "$UNIT_RESULTS"

# 8. Synthetic report generation, mid-workflow resume, and directory ordering tests
RUN_PASS="${ISO_HOME}/mesh-reports/20261221-010000"
RUN_PARTIAL="${ISO_HOME}/mesh-reports/20261221-015000"
RUN_BOOT="${ISO_HOME}/mesh-reports/20261221-020000"
mkdir -p "$RUN_PASS" "$RUN_PARTIAL" "$RUN_BOOT"

cat > "${RUN_PASS}/run-metadata.txt" <<EOF
run_id=20261221-010000
created_utc=2026-12-21T01:00:00Z
boot_id=$(tr -d '[:space:]' < /proc/sys/kernel/random/boot_id)
created_uptime_s=100.0
repo_root=${REPO_ROOT}
repo_revision=656a21b
os_pretty=Ubuntu 24.04.5 LTS
kernel_version=6.8.0-generic
cpu_count=2
mem_total_mib=3800
setup_status=PASS
setup_duration_s=12
build_status=PASS
smoke_status=PASS
smoke_duration_s=4
test_status=PASS
cleanup_status=PASS
passed_test_count=14
overall_failed=0
unknown_override_used=no
kernel_confirmed_fail=0
EOF

rep_out="$(HOME="$ISO_HOME" MESH_VM_RUN_DIR="$RUN_PASS" PATH="${STUB_BIN}:$PATH" bash "$MESH_VM_SH" report 2>&1)"
assert_contains "$rep_out" "overall=PASS" "report on synthetic PASS run succeeds"
rep_md="$(cat "${RUN_PASS}/report.md")"
assert_contains "$rep_md" "NOT COVERED" "report explicitly states proxy Phase A NOT COVERED"

# Mid-workflow report must NOT set finalized=1 or block same-boot resume
cat > "${RUN_PARTIAL}/run-metadata.txt" <<EOF
run_id=20261221-015000
created_utc=2026-12-21T01:50:00Z
boot_id=$(tr -d '[:space:]' < /proc/sys/kernel/random/boot_id)
created_uptime_s=120.0
setup_status=PASS
build_status=PASS
smoke_status=PASS
test_status=NOT RUN
cleanup_status=PASS
overall_failed=0
unknown_override_used=no
kernel_confirmed_fail=0
EOF

rep_mid="$(HOME="$ISO_HOME" MESH_VM_RUN_DIR="$RUN_PARTIAL" PATH="${STUB_BIN}:$PATH" bash "$MESH_VM_SH" report 2>&1)"
assert_contains "$rep_mid" "incomplete sequence" "mid-workflow report shows incomplete sequence"
if grep -q '^finalized=0$' "${RUN_PARTIAL}/run-metadata.txt" || ! grep -q '^finalized=1$' "${RUN_PARTIAL}/run-metadata.txt"; then
  assert_pass "mid-workflow report does not lock run directory with finalized=1"
else
  assert_fail "mid-workflow report does not lock run directory with finalized=1"
fi

# Boot mismatch + failed run must stay FAIL (and never PASS)
cat > "${RUN_BOOT}/run-metadata.txt" <<EOF
run_id=20261221-020000
created_utc=2026-12-21T02:00:00Z
boot_id=00000000-0000-0000-0000-000000000000
created_uptime_s=50.0
setup_status=PASS
build_status=RUNNING
smoke_status=NOT RUN
test_status=NOT RUN
cleanup_status=NOT RUN
overall_failed=0
EOF

rep_boot_out="$(HOME="$ISO_HOME" MESH_VM_RUN_DIR="$RUN_BOOT" PATH="${STUB_BIN}:$PATH" bash "$MESH_VM_SH" report 2>&1)"
assert_contains "$rep_boot_out" "overall=INTERRUPTED" "report detects reboot boot_id mismatch as INTERRUPTED"

# Touch older dir and verify find_latest_run_dir still selects 20261221-020000 by name
touch "$RUN_PASS"
latest_res="$(HOME="$ISO_HOME" bash -c 'source "'"$MESH_VM_SH"'"; find_latest_run_dir')"
assert_contains "$latest_res" "20261221-020000" "find_latest_run_dir orders by run timestamp name, not mtime"

# Same-boot resume after snapshot refresh preserves smoke_status=PASS
resume_check="$(HOME="$ISO_HOME" bash -c '
  source "'"$MESH_VM_SH"'"
  rm -rf "${HOME}/mesh-reports/20261221-020000"
  init_or_resume_run_dir "test" >/dev/null
  printf "%s|%s" "$ACTIVE_RUN_DIR" "$(metadata_get "${ACTIVE_RUN_DIR}/run-metadata.txt" "smoke_status")"
')"
assert_contains "$resume_check" "20261221-015000|PASS" "same-boot resume preserves smoke_status=PASS in 20261221-015000"

assert_no_sentinel_calls "report generation never invokes Docker or external tools"

printf '\n=== Summary: %d passed, %d failed ===\n' "$PASS_COUNT" "$FAIL_COUNT"
if [[ "$FAIL_COUNT" -ne 0 ]]; then
  exit 1
fi
exit 0
