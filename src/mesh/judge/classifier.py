# Stage 2 · Deterministic judge · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Deterministic failure and log classifier for Stage 2 judge."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from mesh.contracts import ReasonCode, VerdictKind

JUDGE_VERSION = "0.1.0"

_TRACEBACK_HEADER = "Traceback (most recent call last):"

_OOM_RE = re.compile(
    r"(?:\b(?:MemoryError|OutOfMemoryError|oom-killer|oom_kill|std::bad_alloc)\b"
    r"|Cannot allocate memory"
    r"|(?:^|\n)Killed(?:\s|$))"
)

_CUDA_RE = re.compile(
    r"(?:No CUDA GPUs are available"
    r"|Found no NVIDIA driver"
    r"|Torch not compiled with CUDA enabled"
    r"|CUDA is not available"
    r"|CUDA not available"
    r"|Attempting to deserialize object on a CUDA device"
    r"|CUDA initialization"
    r"|cudaSetDevice"
    r"|cudaGetDeviceCount"
    r"|cuInit"
    r"|CUDA error"
    r"|cudaError"
    r"|no kernel image is available"
    r"|gpu is required"
    r"|requires a gpu)",
    re.IGNORECASE,
)

_PRIVATE_DATA_RE = re.compile(
    r"(?:MESH_PRIVATE_DATA:"
    r"|PRIVATE_DATA_REQUIRED"
    r"|missing private dataset"
    r"|private dataset(?:\s+is)?\s+(?:not available|unavailable|missing|required)"
    r"|gated dataset(?:\s+is)?\s+(?:not available|unavailable|requires authentication))",
    re.IGNORECASE,
)

_MISSING_FLAG_RE = re.compile(
    r"(?:unrecognized arguments|no such option:|unrecognized option"
    r"|the following arguments are required:\s*--?[\w-]+)",
    re.IGNORECASE,
)

_IMPORT_ERROR_RE = re.compile(
    r"(?:No module named|ModuleNotFoundError:|ImportError:|cannot import name)"
)

_DEP_INSTALL_RE = re.compile(
    r"(?:ResolutionImpossible"
    r"|Could not find a version that satisfies"
    r"|No matching distribution found"
    r"|ERROR: Could not install packages"
    r"|ERROR: Cannot install"
    r"|SolverProblemError"
    r"|UnsatisfiableError"
    r"|pip's dependency resolver"
    r"|failed to resolve"
    r"|No solution found when resolving dependencies)",
    re.IGNORECASE,
)

_ENTRYPOINT_RE = re.compile(
    r"(?:can't open file"
    r"|executable file not found"
    r"|command not found"
    r"|/usr/bin/env:\s+[^\n:]+:\s+No such file or directory"
    r"|unable to start container process:\s*exec:"
    r"|(?:^|\n)(?:/[^\s:]*/)?(?:da|ba|z|a)?sh:\s+(?:\d+:\s+)?[^\n:]+:\s+not found(?:\s|$))"
)


@dataclass(frozen=True)
class ClassificationResult:
    """Typed classification outcome for non-metric or failed runs."""

    verdict: VerdictKind
    reason_code: ReasonCode
    traceback: str | None = None


def extract_traceback(stdout: str, stderr: str) -> str | None:
    """Extract the exact Python traceback or CLI error message from run logs."""
    for stream in (stderr, stdout):
        idx = stream.find(_TRACEBACK_HEADER)
        if idx != -1:
            extracted = stream[idx:].strip()
            if extracted:
                return extracted
    if stderr.strip():
        return stderr.strip()
    if stdout.strip():
        return stdout.strip()
    return None


def classify_failure(
    *,
    exit_code: int,
    stdout: str,
    stderr: str,
    timed_out: bool = False,
    oom_killed: bool = False,
    output_limit_exceeded: bool = False,
    phase: Literal["A_install", "B_run"] = "B_run",
    metric_parsed: bool = False,
) -> ClassificationResult:
    """Map sandbox logs and exit status onto a contract VerdictKind and ReasonCode."""
    if timed_out or exit_code == 124:
        return ClassificationResult(
            verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            reason_code=ReasonCode.TIMEOUT,
            traceback=None,
        )

    if output_limit_exceeded:
        return ClassificationResult(
            verdict=VerdictKind.BUILD_FAILED,
            reason_code=ReasonCode.RUNTIME_ERROR,
            traceback="output limit exceeded",
        )

    combined = f"{stderr}\n{stdout}" if stderr and stdout else (stderr or stdout)

    if oom_killed or exit_code == 137 or (exit_code != 0 and _OOM_RE.search(combined)):
        return ClassificationResult(
            verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            reason_code=ReasonCode.OOM,
            traceback=None,
        )

    if _CUDA_RE.search(combined):
        return ClassificationResult(
            verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            reason_code=ReasonCode.GPU_REQUIRED,
            traceback=None,
        )

    if _PRIVATE_DATA_RE.search(combined):
        return ClassificationResult(
            verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            reason_code=ReasonCode.PRIVATE_DATA,
            traceback=None,
        )

    tb = extract_traceback(stdout, stderr)

    if _MISSING_FLAG_RE.search(combined):
        return ClassificationResult(
            verdict=VerdictKind.BUILD_FAILED,
            reason_code=ReasonCode.MISSING_FLAG,
            traceback=tb or f"Process exited with code {exit_code}",
        )

    if _IMPORT_ERROR_RE.search(combined):
        return ClassificationResult(
            verdict=VerdictKind.BUILD_FAILED,
            reason_code=ReasonCode.IMPORT_ERROR,
            traceback=tb or f"Process exited with code {exit_code}",
        )

    if _DEP_INSTALL_RE.search(combined) or (phase == "A_install" and exit_code != 0):
        return ClassificationResult(
            verdict=VerdictKind.BUILD_FAILED,
            reason_code=ReasonCode.DEP_INSTALL_FAILED,
            traceback=tb or f"Dependency installation exited with code {exit_code}",
        )

    has_py_traceback = _TRACEBACK_HEADER in combined
    if exit_code == 127 or _ENTRYPOINT_RE.search(combined):
        return ClassificationResult(
            verdict=VerdictKind.BUILD_FAILED,
            reason_code=ReasonCode.ENTRYPOINT_NOT_FOUND,
            traceback=tb or f"Entrypoint not found (exit code {exit_code})",
        )

    if exit_code != 0 or has_py_traceback:
        return ClassificationResult(
            verdict=VerdictKind.BUILD_FAILED,
            reason_code=ReasonCode.RUNTIME_ERROR,
            traceback=tb or f"Process exited with code {exit_code}",
        )

    if not metric_parsed:
        return ClassificationResult(
            verdict=VerdictKind.UNVERIFIABLE_NO_ARTIFACTS,
            reason_code=ReasonCode.METRIC_NOT_FOUND,
            traceback=None,
        )

    return ClassificationResult(
        verdict=VerdictKind.BUILD_FAILED,
        reason_code=ReasonCode.RUNTIME_ERROR,
        traceback=tb or "Unexpected failure classification",
    )
