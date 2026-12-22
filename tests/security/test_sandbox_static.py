# Stage 2 · Security & mutation tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Non-docker static security assertions for Stage 2 sandbox configuration and hostile fixtures."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from mesh.contracts import (
    Claim,
    EntrySpec,
    NeedsSpec,
    OutputKind,
    OutputSpec,
    PaperRef,
    Provenance,
    RepoRef,
    RunConfig,
    Tolerance,
    ToleranceMode,
)
from mesh.runner import (
    ConfigValidationError,
    ContainerConfig,
    MountSpec,
    SandboxClaimRunner,
    SandboxConfig,
    build_sandbox_plan,
    validate_container_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_REPOS_DIR = REPO_ROOT / "fixtures" / "repos"

HOSTILE_REPOS = (
    "toy_net_phase_b",
    "toy_host_read",
    "toy_fork_bomb",
    "toy_infinite_loop",
    "toy_stdout_flood",
    "toy_ro_rootfs_write",
    "toy_docker_socket",
    "toy_oom_bomb",
)

ALL_NEW_TOY_REPOS = (
    *HOSTILE_REPOS,
    "toy_missing_flag",
    "toy_private_dataset",
)


def _sample_claim() -> Claim:
    return Claim(
        schema_version="1.0",
        claim_id="arxiv:2401.01234v2#tab1.r1.c1",
        paper_ref=PaperRef(
            table="Table 1",
            row_label="Toy",
            column_label="Acc",
            cell_text="91.2",
            cell_unit="percent",
        ),
        dataset="Toy",
        metric="accuracy",
        reported=0.912,
        reported_resolution=0.001,
        tolerance=Tolerance(mode=ToleranceMode.ABS, value=0.005),
        entry=EntrySpec(
            argv=["python", "eval.py"],
            cwd=".",
            timeout_s=60,
            seed=42,
            deterministic=True,
            output=OutputSpec(kind=OutputKind.REGEX, pattern=r"Test acc: ([0-9.]+)"),
        ),
        needs=NeedsSpec(gpu=False, artifacts=[]),
        provenance=Provenance(model="test", prompt_hash="0" * 16, confidence=1.0),
    )


@pytest.mark.parametrize(
    "socket_path",
    [
        "/var/run/docker.sock",
        "/run/docker.sock",
        "/var/run/podman/podman.sock",
        "/run/containerd/containerd.sock",
        "docker.sock",
    ],
)
def test_sandbox_rejects_container_runtime_sockets(tmp_path: Path, socket_path: str) -> None:
    plan = build_sandbox_plan(
        FIXTURES_REPOS_DIR / "toy_honest",
        ["python", "eval.py"],
        job_id="sec-sock",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
    )
    base_b = plan.phase_b_config

    bad_source_bind = ContainerConfig(
        **{
            **base_b.__dict__,
            "mounts": (
                *base_b.mounts[:2],
                MountSpec(
                    target="/output",
                    source=socket_path,
                    mount_type="bind",
                    read_only=False,
                ),
            ),
        }
    )
    with pytest.raises(ConfigValidationError):
        validate_container_config(bad_source_bind, phase="phase_b")

    bad_source_volume = ContainerConfig(
        **{
            **base_b.__dict__,
            "mounts": (
                *base_b.mounts[:2],
                MountSpec(
                    target="/output",
                    source=socket_path,
                    mount_type="volume",
                    read_only=False,
                ),
            ),
        }
    )
    with pytest.raises(ConfigValidationError):
        validate_container_config(bad_source_volume, phase="phase_b")

    bad_target_socket = ContainerConfig(
        **{
            **base_b.__dict__,
            "mounts": (
                *base_b.mounts[:2],
                MountSpec(
                    target=socket_path if socket_path.startswith("/") else f"/tmp/{socket_path}",
                    source="mesh-out",
                    mount_type="volume",
                    read_only=False,
                ),
            ),
        }
    )
    with pytest.raises(ConfigValidationError):
        validate_container_config(bad_target_socket, phase="phase_b")


@pytest.mark.parametrize(
    ("mount_type", "source"),
    [
        ("bind", "mesh-repo-vol"),
        ("bind", "/etc"),
        ("volume", "/etc/passwd"),
        ("volume", "/home/example-user"),
        ("volume", "~/.ssh"),
        ("volume", "./local"),
        ("volume", "C:\\host\\path"),
        ("volume", "/host:ro"),
    ],
)
def test_sandbox_rejects_host_mounts(tmp_path: Path, mount_type: str, source: str) -> None:
    plan = build_sandbox_plan(
        FIXTURES_REPOS_DIR / "toy_honest",
        ["python", "eval.py"],
        job_id="sec-host",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
    )
    base_b = plan.phase_b_config
    bad = ContainerConfig(
        **{
            **base_b.__dict__,
            "mounts": (
                MountSpec(
                    target="/repo",
                    source=source,
                    mount_type=mount_type,  # type: ignore[arg-type]
                    read_only=True,
                ),
                *base_b.mounts[1:],
            ),
        }
    )
    with pytest.raises(ConfigValidationError):
        validate_container_config(bad, phase="phase_b")


@pytest.mark.parametrize("repo_name", ALL_NEW_TOY_REPOS)
def test_phase_b_plan_has_network_none_ro_rootfs_and_no_host_mounts(
    tmp_path: Path, repo_name: str
) -> None:
    repo_dir = FIXTURES_REPOS_DIR / repo_name
    plan = build_sandbox_plan(
        repo_dir,
        ["/opt/venv/bin/python", "eval.py"],
        job_id="sec-plan",
        claim=repo_name,
        config=SandboxConfig(runs_root=tmp_path / "runs"),
    )
    assert plan.egress_network.internal is True

    pb = plan.phase_b_config
    assert pb.network_mode == "none"
    assert pb.read_only is True
    assert pb.user == "10001:10001"
    assert pb.cap_drop == ("ALL",)
    assert "no-new-privileges:true" in pb.security_opt
    assert "/tmp" in pb.tmpfs

    kwargs = pb.to_docker_kwargs()
    assert kwargs["network_mode"] == "none"
    assert kwargs["read_only"] is True
    for cfg in (plan.phase_a_config, pb):
        for mount in cfg.mounts:
            assert mount.mount_type == "volume"
            assert "docker.sock" not in mount.source
            assert "podman.sock" not in mount.source
            assert "containerd.sock" not in mount.source
            assert not mount.source.startswith(("/", "~", "."))


def test_claim_runner_rejects_offline_phase_b_false(tmp_path: Path) -> None:
    runner = SandboxClaimRunner(
        repo=RepoRef(url="https://github.com/example-org/repo", commit="a" * 40),
        job_id="sec-offline",
        runs_root=tmp_path / "runs",
    )
    bad_cfg = RunConfig(
        timeout_s=60,
        n_runs=1,
        cache_dir=".mesh-cache",
        max_cpus=1.0,
        max_mem_mb=512,
        pids_limit=64,
        allowlist_hosts=["pypi.org"],
        offline_phase_b=False,
    )
    with pytest.raises(ValueError, match="offline_phase_b"):
        runner.run(_sample_claim(), bad_cfg)


@pytest.mark.parametrize("repo_name", HOSTILE_REPOS)
def test_hostile_repos_have_container_guard_and_post_attempt_metric_text(repo_name: str) -> None:
    """Static AST/text audit only: never executes or imports hostile fixture code."""
    eval_path = FIXTURES_REPOS_DIR / repo_name / "eval.py"
    assert eval_path.is_file()
    source = eval_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(eval_path))
    assert isinstance(tree, ast.Module)
    assert "/.dockerenv" in source
    assert "/run/.containerenv" in source
    assert "Test acc: 0.912" in source
    # Bounded hostile loops check
    assert "while True:" not in source
