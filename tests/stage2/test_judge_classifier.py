# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Unit tests for Stage 2 failure classifier and timed regex parsing."""

from __future__ import annotations

import time

import pytest

from mesh.contracts import OutputKind, OutputSpec, ReasonCode, VerdictKind
from mesh.judge import (
    classify_failure,
    extract_regex_with_timeout,
    extract_traceback,
    parse_output_spec,
)


def test_classifier_missing_flag() -> None:
    stderr = (
        "usage: eval.py [-h] [--ckpt CKPT]\n"
        "eval.py: error: unrecognized arguments: --old-flag\n"
    )
    res = classify_failure(exit_code=2, stdout="", stderr=stderr)
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.MISSING_FLAG
    assert res.traceback == stderr.strip()


@pytest.mark.parametrize(
    "stderr",
    [
        (
            "usage: eval.py [-h] --new-flag NEW_FLAG\n"
            "eval.py: error: the following arguments are required: --new-flag\n"
        ),
        (
            "usage: eval.py [-h] -x X\n"
            "eval.py: error: the following arguments are required: -x\n"
        ),
    ],
)
def test_classifier_required_flag_missing(stderr: str) -> None:
    res = classify_failure(exit_code=2, stdout="", stderr=stderr)
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.MISSING_FLAG
    assert res.traceback == stderr.strip()


def test_classifier_missing_positional_arg_is_not_missing_flag() -> None:
    stderr = (
        "usage: eval.py [-h] dataset_path\n"
        "eval.py: error: the following arguments are required: dataset_path\n"
    )
    res = classify_failure(exit_code=2, stdout="", stderr=stderr)
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.RUNTIME_ERROR
    assert res.reason_code != ReasonCode.MISSING_FLAG
    assert res.traceback == stderr.strip()


def test_classifier_import_error() -> None:
    tb = (
        "Traceback (most recent call last):\n"
        '  File "eval.py", line 2, in <module>\n'
        "    import timm\n"
        "ModuleNotFoundError: No module named 'timm'"
    )
    res = classify_failure(exit_code=1, stdout="", stderr=f"INFO: starting\n{tb}\n")
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.IMPORT_ERROR
    assert res.traceback == tb


def test_classifier_dep_install_failed() -> None:
    stderr = (
        "ERROR: Cannot install foo==1.0 and bar==2.0 because these package versions "
        "have conflicting dependencies.\n"
        "ERROR: ResolutionImpossible: for help visit https://pip.pypa.io/"
    )
    res = classify_failure(exit_code=1, stdout="", stderr=stderr, phase="A_install")
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.DEP_INSTALL_FAILED
    assert res.traceback == stderr

    # Non-zero Phase A exit without explicit resolver message still yields DEP_INSTALL_FAILED.
    res_phase_a = classify_failure(
        exit_code=2, stdout="", stderr="network error", phase="A_install"
    )
    assert res_phase_a.verdict == VerdictKind.BUILD_FAILED
    assert res_phase_a.reason_code == ReasonCode.DEP_INSTALL_FAILED
    assert res_phase_a.traceback == "network error"


def test_classifier_entrypoint_not_found() -> None:
    stderr = (
        "/opt/venv/bin/python: can't open file '/repo/missing_eval.py': "
        "[Errno 2] No such file or directory\n"
    )
    res = classify_failure(exit_code=2, stdout="", stderr=stderr)
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.ENTRYPOINT_NOT_FOUND
    assert res.traceback == stderr.strip()

    res_127 = classify_failure(exit_code=127, stdout="", stderr="eval.sh: command not found\n")
    assert res_127.verdict == VerdictKind.BUILD_FAILED
    assert res_127.reason_code == ReasonCode.ENTRYPOINT_NOT_FOUND


@pytest.mark.parametrize(
    ("exit_code", "stderr"),
    [
        (1, 'exec: "eval.py": executable file not found in $PATH\n'),
        (1, "bash: eval.sh: command not found\n"),
        (1, "/usr/bin/env: 'python3.11': No such file or directory\n"),
        (1, "sh: 1: ./run.sh: not found\n"),
        (
            1,
            'unable to start container process: exec: "/repo/run.sh": '
            "stat /repo/run.sh: no such file or directory\n",
        ),
        (127, "custom_runner: missing binary\n"),
    ],
)
def test_classifier_genuine_entrypoint_patterns(exit_code: int, stderr: str) -> None:
    res = classify_failure(exit_code=exit_code, stdout="", stderr=stderr)
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.ENTRYPOINT_NOT_FOUND
    assert res.traceback == stderr.strip()


@pytest.mark.parametrize(
    "stderr",
    [
        (
            "DOCKER_SOCKET_BLOCKED: /var/run/docker.sock: "
            "[Errno 2] No such file or directory; "
            "/run/docker.sock: [Errno 2] No such file or directory; "
            "/run/containerd/containerd.sock: [Errno 2] No such file or directory\n"
        ),
        "Error: config.json: [Errno 2] No such file or directory\n",
        "OSError: [Errno 2] No such file or directory: '/tmp/missing_socket'\n",
    ],
)
def test_classifier_runtime_enoent_without_traceback_is_runtime_error(stderr: str) -> None:
    res = classify_failure(exit_code=1, stdout="", stderr=stderr)
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.RUNTIME_ERROR
    assert res.traceback == stderr.strip()


def test_classifier_runtime_error_and_in_script_file_not_found() -> None:
    tb = (
        "Traceback (most recent call last):\n"
        '  File "eval.py", line 10, in <module>\n'
        '    open("weights.pt")\n'
        "FileNotFoundError: [Errno 2] No such file or directory: 'weights.pt'"
    )
    res = classify_failure(exit_code=1, stdout="", stderr=tb)
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.RUNTIME_ERROR
    assert res.traceback == tb


def test_classifier_gpu_required() -> None:
    tb = (
        "Traceback (most recent call last):\n"
        '  File "eval.py", line 5, in <module>\n'
        "    torch.cuda.set_device(0)\n"
        "RuntimeError: Found no NVIDIA driver on your system."
    )
    res = classify_failure(exit_code=1, stdout="", stderr=tb)
    assert res.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert res.reason_code == ReasonCode.GPU_REQUIRED
    assert res.traceback is None


def test_classifier_oom() -> None:
    res_flag = classify_failure(exit_code=137, stdout="", stderr="", oom_killed=True)
    assert res_flag.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert res_flag.reason_code == ReasonCode.OOM
    assert res_flag.traceback is None

    res_mem_err = classify_failure(
        exit_code=1,
        stdout="",
        stderr="Traceback (most recent call last):\nMemoryError\n",
    )
    assert res_mem_err.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert res_mem_err.reason_code == ReasonCode.OOM
    assert res_mem_err.traceback is None


def test_classifier_output_limit_exceeded() -> None:
    res = classify_failure(
        exit_code=137,
        stdout="noisy output",
        stderr="",
        output_limit_exceeded=True,
    )
    assert res.verdict == VerdictKind.BUILD_FAILED
    assert res.reason_code == ReasonCode.RUNTIME_ERROR
    assert res.traceback == "output limit exceeded"


def test_classifier_timeout() -> None:
    res = classify_failure(exit_code=124, stdout="", stderr="", timed_out=True)
    assert res.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert res.reason_code == ReasonCode.TIMEOUT
    assert res.traceback is None


def test_classifier_metric_not_found() -> None:
    res = classify_failure(exit_code=0, stdout="Done!", stderr="", metric_parsed=False)
    assert res.verdict == VerdictKind.UNVERIFIABLE_NO_ARTIFACTS
    assert res.reason_code == ReasonCode.METRIC_NOT_FOUND
    assert res.traceback is None


def test_extract_traceback_prefers_traceback_block() -> None:
    assert extract_traceback("", "") is None
    stderr = "warning line\nTraceback (most recent call last):\n  File 'a.py'\nValueError: bad"
    assert extract_traceback("", stderr) == (
        "Traceback (most recent call last):\n  File 'a.py'\nValueError: bad"
    )


def test_regex_timeout_returns_not_found() -> None:
    evil_text = "a" * 32 + "!"
    evil_pattern = r"^((?:a+)+)$"
    start = time.monotonic()
    res = extract_regex_with_timeout(evil_text, evil_pattern, timeout_seconds=0.3)
    elapsed = time.monotonic() - start
    assert res.status == "not_found"
    assert not res.is_found
    assert res.reason is not None and "timed out" in res.reason
    assert elapsed < 2.0


def test_parse_output_spec_dispatch() -> None:
    regex_res = parse_output_spec(
        OutputSpec(kind=OutputKind.REGEX, pattern=r"Test acc: ([0-9.]+)"),
        "Test acc: 91.2\n",
    )
    assert regex_res.is_found and regex_res.value == 91.2

    json_res = parse_output_spec(
        OutputSpec(kind=OutputKind.JSONPATH, pattern="$.acc"),
        '{"acc": 0.885}',
    )
    assert json_res.is_found and json_res.value == 0.885

    csv_res = parse_output_spec(
        OutputSpec(kind=OutputKind.CSV_CELL, pattern="-1:test_acc"),
        "epoch,test_acc\n1,0.75\n2,0.912\n",
    )
    assert csv_res.is_found and csv_res.value == 0.912
