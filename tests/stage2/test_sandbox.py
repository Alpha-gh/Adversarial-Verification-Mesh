"""Offline unit tests for the Stage 2 two-phase Docker sandbox runner."""

from __future__ import annotations

import io
import json
import tarfile
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from docker.errors import APIError, NotFound

from mesh.runner import sandbox as sandbox_mod
from mesh.runner.envdetect import InstallPlan
from mesh.runner.sandbox import (
    ArtifactSpec,
    ConfigValidationError,
    ContainerConfig,
    DisallowedArtifactUrlError,
    MountSpec,
    NetworkSpec,
    PhaseAFailedError,
    ResourceLimits,
    SandboxConfig,
    UnsupportedEnvironmentError,
    build_sandbox_plan,
    is_allowlisted_url,
    run_in_sandbox,
    validate_artifact_spec,
    validate_container_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _tar_bytes_for_file(arcname: str, data: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo(name=arcname)
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@dataclass
class FakeVolume:
    name: str
    labels: dict[str, str]
    removed: bool = False

    def remove(self, force: bool = False) -> None:
        self.removed = True


@dataclass
class FakeNetwork:
    name: str
    driver: str
    internal: bool
    labels: dict[str, str]
    connected: list[tuple[Any, list[str] | None]] = field(default_factory=list)
    removed: bool = False

    def connect(self, container: Any, aliases: list[str] | None = None) -> None:
        self.connected.append((container, aliases))

    def remove(self) -> None:
        self.removed = True


@dataclass
class FakeContainer:
    kwargs: dict[str, Any]
    client: FakeDockerClient
    log_factory: (
        Callable[[FakeContainer], Iterable[tuple[bytes | None, bytes | None]]] | None
    ) = None
    files_out: dict[str, bytes] = field(default_factory=dict)
    stats_snapshots: list[dict[str, Any]] = field(default_factory=list)
    exit_code: int = 0
    wait_hook: Callable[[FakeContainer, float | None], int] | None = None
    started: bool = False
    killed: bool = False
    removed: bool = False
    archives_put: list[tuple[str, bytes]] = field(default_factory=list)
    _done: threading.Event = field(default_factory=threading.Event)
    _stats_idx: int = 0

    @property
    def name(self) -> str:
        return str(self.kwargs.get("name", ""))

    def put_archive(self, path: str, data: bytes) -> bool:
        self.archives_put.append((path, data))
        return True

    def get_archive(self, path: str) -> tuple[list[bytes], dict[str, Any]]:
        if path not in self.files_out:
            raise NotFound(f"not found: {path}")
        tar_data = _tar_bytes_for_file(Path(path).name, self.files_out[path])
        return [tar_data], {"name": Path(path).name, "size": len(self.files_out[path])}

    def start(self) -> None:
        self.started = True

    def kill(self) -> None:
        self.killed = True
        self._done.set()

    def remove(self, force: bool = False) -> None:
        self.removed = True

    def commit(self, repository: str, tag: str) -> dict[str, str]:
        full = f"{repository}:{tag}"
        self.client.committed_images.append(full)
        return {"Id": full}

    def logs(
        self,
        *,
        stdout: bool = True,
        stderr: bool = True,
        stream: bool = True,
        follow: bool = True,
        demux: bool = True,
    ) -> Iterable[tuple[bytes | None, bytes | None]]:
        if self.log_factory is not None:
            yield from self.log_factory(self)
        self._done.set()

    def stats(self, stream: bool = False) -> dict[str, Any]:
        if not self.stats_snapshots:
            return {"memory_stats": {"usage": 1024}}
        idx = min(self._stats_idx, len(self.stats_snapshots) - 1)
        self._stats_idx += 1
        return self.stats_snapshots[idx]

    def wait(self, timeout: float | None = None) -> dict[str, int]:
        if self.wait_hook is not None:
            code = self.wait_hook(self, timeout)
            return {"StatusCode": code}
        self._done.wait(timeout=2.0)
        return {"StatusCode": 137 if self.killed else self.exit_code}


class _ContainersAPI:
    def __init__(self, client: FakeDockerClient) -> None:
        self._client = client

    def create(self, **kwargs: Any) -> FakeContainer:
        container = self._client.make_container(kwargs)
        self._client.created_containers.append(container)
        return container


class _NetworksAPI:
    def __init__(self, client: FakeDockerClient) -> None:
        self._client = client

    def create(
        self,
        *,
        name: str,
        driver: str = "bridge",
        internal: bool = False,
        labels: dict[str, str] | None = None,
    ) -> FakeNetwork:
        net = FakeNetwork(name=name, driver=driver, internal=internal, labels=dict(labels or {}))
        self._client.created_networks.append(net)
        return net


class _VolumesAPI:
    def __init__(self, client: FakeDockerClient) -> None:
        self._client = client

    def create(self, *, name: str, labels: dict[str, str] | None = None) -> FakeVolume:
        vol = FakeVolume(name=name, labels=dict(labels or {}))
        self._client.created_volumes.append(vol)
        return vol


class _ImagesAPI:
    def __init__(self, client: FakeDockerClient) -> None:
        self._client = client

    def remove(self, *, image: str, force: bool = False) -> None:
        self._client.removed_images.append(image)


class FakeDockerClient:
    def __init__(
        self,
        container_customizer: Callable[[FakeContainer], None] | None = None,
    ) -> None:
        self.created_containers: list[FakeContainer] = []
        self.created_networks: list[FakeNetwork] = []
        self.created_volumes: list[FakeVolume] = []
        self.committed_images: list[str] = []
        self.removed_images: list[str] = []
        self._customizer = container_customizer
        self.containers = _ContainersAPI(self)
        self.networks = _NetworksAPI(self)
        self.volumes = _VolumesAPI(self)
        self.images = _ImagesAPI(self)

    def make_container(self, kwargs: dict[str, Any]) -> FakeContainer:
        container = FakeContainer(kwargs=kwargs, client=self)
        if self._customizer is not None:
            self._customizer(container)
        return container


def _make_sample_repo(tmp_path: Path, *, with_reqs: bool = True) -> Path:
    repo = tmp_path / "sample_repo"
    repo.mkdir()
    (repo / "eval.py").write_text("print(\047Test acc: 0.900\047)\n", encoding="utf-8")
    if with_reqs:
        (repo / "requirements.txt").write_text("numpy>=1.24\n", encoding="utf-8")
    return repo


def test_dockerfiles_have_non_root_user_and_uv() -> None:
    for py_tag, base in (("310", "3.10"), ("311", "3.11"), ("312", "3.12")):
        df = REPO_ROOT / "docker" / f"Dockerfile.py{py_tag}"
        assert df.is_file(), f"Missing {df}"
        text = df.read_text(encoding="utf-8")
        assert f"FROM python:{base}-slim" in text
        assert "/uv" in text
        assert "useradd" in text
        assert "USER 10001:10001" in text


def test_egress_proxy_config_enforces_allowlist() -> None:
    allowlist_path = REPO_ROOT / "docker" / "egress-proxy" / "allowlist.txt"
    squid_path = REPO_ROOT / "docker" / "egress-proxy" / "squid.conf"
    proxy_df = REPO_ROOT / "docker" / "egress-proxy" / "Dockerfile"
    assert allowlist_path.is_file()
    assert squid_path.is_file()
    assert proxy_df.is_file()

    allowlist_lines = {
        line.strip()
        for line in allowlist_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    expected_hosts = {
        "pypi.org",
        "files.pythonhosted.org",
        "huggingface.co",
        "github.com",
        "objects.githubusercontent.com",
    }
    assert expected_hosts <= allowlist_lines
    assert "*" not in allowlist_lines

    squid_text = squid_path.read_text(encoding="utf-8")
    assert "http_access deny CONNECT !SSL_ports" in squid_text
    assert "http_access allow allowed_domains" in squid_text
    assert "http_access deny all" in squid_text


def test_allowlist_url_and_artifact_validation() -> None:
    assert is_allowlisted_url("https://pypi.org/simple/numpy/")
    assert is_allowlisted_url("https://files.pythonhosted.org/packages/a.whl")
    assert is_allowlisted_url("https://huggingface.co/bert-base-uncased/resolve/main/config.json")
    assert is_allowlisted_url("https://cdn-lfs.huggingface.co/repos/123")
    assert is_allowlisted_url("https://cas-bridge.xethub.hf.co/obj")
    assert is_allowlisted_url("https://github.com/org/repo/releases/download/v1.0/weights.pt")
    assert is_allowlisted_url("https://objects.githubusercontent.com/github-production-release-asset/1")

    assert not is_allowlisted_url("http://pypi.org/simple/numpy/")
    assert not is_allowlisted_url("https://user:pass@pypi.org/simple/")
    assert not is_allowlisted_url("https://evil.example.com/payload.bin")
    assert not is_allowlisted_url("https://github.com/org/repo/blob/main/README.md")

    with pytest.raises(DisallowedArtifactUrlError):
        validate_artifact_spec(ArtifactSpec(url="https://evil.example.com/model.bin"))
    with pytest.raises(ConfigValidationError):
        validate_artifact_spec(
            ArtifactSpec(url="https://huggingface.co/a/b/resolve/main/f.bin", sha256="bad")
        )
    with pytest.raises(ConfigValidationError):
        validate_artifact_spec(
            ArtifactSpec(url="https://huggingface.co/a/b/resolve/main/f.bin", subdir="../escape")
        )


def test_phase_b_security_flags_and_absent_mounts(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path)
    plan = build_sandbox_plan(
        repo,
        ["/opt/venv/bin/python", "eval.py", "--seed", "7"],
        job_id="job-1",
        claim="claim-a",
        attempt=0,
        config=SandboxConfig(runs_root=tmp_path / "runs", seed=7),
    )

    # Phase A internal network invariant
    assert plan.egress_network.internal is True
    assert plan.phase_a_config.network_mode == plan.egress_network.name
    assert plan.phase_a_config.environment["HTTPS_PROXY"] == plan.egress_network.proxy_url

    # Phase B inspectable security flags
    pb = plan.phase_b_config
    assert pb.network_mode == "none"
    assert pb.read_only is True
    assert "/tmp" in pb.tmpfs
    assert pb.cap_drop == ("ALL",)
    assert "no-new-privileges:true" in pb.security_opt
    assert pb.user == "10001:10001"
    assert pb.resources.pids_limit > 0
    assert pb.resources.mem_limit
    assert pb.resources.nano_cpus > 0
    assert pb.environment["SEED"] == "7"
    assert pb.environment["PYTHONHASHSEED"] == "7"
    assert pb.environment["CUBLAS_WORKSPACE_CONFIG"] == ":4096:8"

    # Exactly 3 mounts: repo (ro), cache (ro), output (rw); no socket or host bind paths
    assert len(pb.mounts) == 3
    mount_summary = {(m.target, m.mount_type, m.read_only) for m in pb.mounts}
    assert mount_summary == {
        ("/repo", "volume", True),
        ("/cache", "volume", True),
        ("/output", "volume", False),
    }

    kwargs = pb.to_docker_kwargs()
    assert kwargs["network_mode"] == "none"
    assert kwargs["read_only"] is True
    assert kwargs["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in kwargs["security_opt"]
    for cfg in (plan.phase_a_config, pb):
        for m in cfg.mounts:
            assert m.mount_type == "volume"
            assert "docker.sock" not in m.source
            assert not m.source.startswith(("/", "~", "."))
            assert ":" not in m.source


def test_validator_rejects_missing_security_flags_socket_and_host_mounts(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path)
    plan = build_sandbox_plan(
        repo,
        ["python", "eval.py"],
        job_id="job",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
    )
    base = plan.phase_b_config

    bad_configs = [
        ContainerConfig(**{**base.__dict__, "network_mode": "bridge"}),
        ContainerConfig(**{**base.__dict__, "read_only": False}),
        ContainerConfig(**{**base.__dict__, "tmpfs": {}}),
        ContainerConfig(**{**base.__dict__, "cap_drop": ()}),
        ContainerConfig(**{**base.__dict__, "security_opt": ()}),
        ContainerConfig(**{**base.__dict__, "user": "0:0"}),
        ContainerConfig(**{**base.__dict__, "user": "root"}),
        ContainerConfig(**{**base.__dict__, "resources": ResourceLimits(pids_limit=0)}),
        ContainerConfig(
            **{
                **base.__dict__,
                "mounts": (
                    *base.mounts[:2],
                    MountSpec(
                        target="/output",
                        source="/var/run/docker.sock",
                        mount_type="bind",
                        read_only=False,
                    ),
                ),
            }
        ),
        ContainerConfig(
            **{
                **base.__dict__,
                "mounts": (
                    MountSpec(
                        target="/repo", source="/host/repo", mount_type="bind", read_only=True
                    ),
                    *base.mounts[1:],
                ),
            }
        ),
        ContainerConfig(
            **{
                **base.__dict__,
                "mounts": (
                    *base.mounts,
                    MountSpec(
                        target="/extra", source="extra-vol", mount_type="volume", read_only=True
                    ),
                ),
            }
        ),
    ]
    for bad in bad_configs:
        with pytest.raises(ConfigValidationError):
            validate_container_config(bad, phase="phase_b")

    with pytest.raises(ConfigValidationError):
        validate_container_config(
            plan.phase_a_config,
            phase="phase_a",
            expected_egress_network=NetworkSpec(
                name=plan.egress_network.name,
                proxy_container_name=plan.egress_network.proxy_container_name,
                internal=False,
            ),
        )


def test_run_in_sandbox_two_phase_incremental_logs_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _make_sample_repo(tmp_path)
    artifact_url = "https://huggingface.co/org/model/resolve/main/weights.bin"
    expected_sha = "a" * 64

    recorded_statuses: list[tuple[str, str]] = []
    orig_write_status = sandbox_mod._write_status

    def _spy_status(status_path: Path, payload: dict[str, Any]) -> None:
        recorded_statuses.append((str(payload.get("phase")), str(payload.get("outcome"))))
        orig_write_status(status_path, payload)

    monkeypatch.setattr(sandbox_mod, "_write_status", _spy_status)

    chunk_gate = threading.Event()
    phase_b_stdout_path = tmp_path / "runs" / "job-42" / "runs" / "claim-1" / "2" / "stdout.txt"
    observed_incremental: dict[str, bytes] = {}

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b"numpy==1.26.4\n"
            container.files_out["/cache/.manifest.json"] = json.dumps(
                {"weights.bin": {"url": artifact_url, "sha256": expected_sha, "size_bytes": 12}}
            ).encode("utf-8")
            container.log_factory = lambda _c: iter(
                [(b"[phase_a] installing\n", b"[phase_a] uv ok\n")]
            )
        elif phase == "phase_b":
            container.stats_snapshots = [
                {"memory_stats": {"usage": 4096}},
                {"memory_stats": {"usage": 16384, "stats": {"peak_anon": 32768}}},
            ]

            def phase_b_logs(_c: FakeContainer) -> Iterable[tuple[bytes | None, bytes | None]]:
                yield (b"step 1\n", None)
                # Wait briefly for test observer or flush directly to verify incremental writes
                deadline = threading.Event()
                deadline.wait(0.05)
                if phase_b_stdout_path.exists():
                    observed_incremental["mid"] = phase_b_stdout_path.read_bytes()
                chunk_gate.set()
                yield (b"Test acc: 0.900\n", b"warn: sample\n")

            container.log_factory = phase_b_logs

    client = FakeDockerClient(container_customizer=customizer)
    cfg = SandboxConfig(runs_root=tmp_path / "runs", seed=99)
    result = run_in_sandbox(
        repo,
        ["/opt/venv/bin/python", "eval.py", "--seed", "99"],
        job_id="job-42",
        claim="claim-1",
        attempt=2,
        artifacts=[ArtifactSpec(url=artifact_url, sha256=expected_sha)],
        config=cfg,
        docker_client=client,
    )

    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.output_limit_exceeded is False
    assert result.failure_reason is None
    assert result.pip_freeze == ("numpy==1.26.4",)
    assert result.artifact_hashes == {"weights.bin": expected_sha}
    assert result.peak_memory_bytes == 32768
    assert result.wall_time_seconds >= 0.0

    # Incremental flush verified while container was still streaming
    assert chunk_gate.is_set()
    assert observed_incremental["mid"] == b"step 1\n"

    # Phase A logs separated from Phase B stdout.txt / stderr.txt
    assert result.stdout_path == phase_b_stdout_path
    assert result.stdout_path.read_text(encoding="utf-8") == "step 1\nTest acc: 0.900\n"
    assert result.stderr_path.read_text(encoding="utf-8") == "warn: sample\n"
    assert "[phase_a] installing" in result.phase_a_stdout_path.read_text(encoding="utf-8")
    assert "[phase_a] uv ok" in result.phase_a_stderr_path.read_text(encoding="utf-8")

    # Phase A network created with internal=True and proxy attached
    assert len(client.created_networks) == 1
    assert client.created_networks[0].internal is True
    assert client.created_networks[0].removed is True
    assert len(client.created_networks[0].connected) == 1

    # Phase A script includes uv pip with pip fallback
    phase_a_containers = [
        c
        for c in client.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_a"
    ]
    assert len(phase_a_containers) == 1
    phase_a_script = phase_a_containers[0].kwargs["command"][2]
    assert "uv" in phase_a_script and "pip" in phase_a_script

    # All containers, ephemeral Phase B image, networks, and volumes cleaned up
    assert all(c.removed for c in client.created_containers)
    assert all(v.removed for v in client.created_volumes)
    assert client.removed_images == client.committed_images == [result.plan.phase_b_image_tag]

    # Status file transitions
    phases_seen = [p for p, _ in recorded_statuses]
    assert phases_seen == ["initializing", "phase_a", "phase_b", "cleaning_up", "done"]
    final_status = json.loads(result.status_path.read_text(encoding="utf-8"))
    assert final_status["phase"] == "done"
    assert final_status["outcome"] == "completed"
    assert final_status["reason"] is None


def test_output_cap_exceeded_kills_container_immediately(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path, with_reqs=False)
    chunks_yielded = 0

    def customizer(container: FakeContainer) -> None:
        nonlocal chunks_yielded
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            def flood(c: FakeContainer) -> Iterable[tuple[bytes | None, bytes | None]]:
                nonlocal chunks_yielded
                for idx in range(20):
                    if c.killed:
                        break
                    chunks_yielded += 1
                    yield (f"line-{idx:02d}-xxxxxxxxxx\n".encode(), None)

            container.log_factory = flood

    client = FakeDockerClient(container_customizer=customizer)
    cfg = SandboxConfig(runs_root=tmp_path / "runs", max_output_bytes=25)
    result = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-cap",
        claim="flood",
        attempt=0,
        config=cfg,
        docker_client=client,
    )

    assert result.output_limit_exceeded is True
    assert result.timed_out is False
    assert result.failure_reason == "output_limit_exceeded"
    assert result.stdout_truncated is True
    assert result.stdout_bytes == 25
    assert chunks_yielded < 5  # killed immediately without running all 20 chunks

    phase_b_c = next(
        c
        for c in client.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_c.killed is True
    assert all(c.removed for c in client.created_containers)
    assert all(v.removed for v in client.created_volumes)
    assert client.removed_images == [result.plan.phase_b_image_tag]

    status = json.loads(result.status_path.read_text(encoding="utf-8"))
    assert status["outcome"] == "failed"
    assert status["reason"] == "output_limit_exceeded"


def test_phase_b_timeout_kills_and_cleans_up(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            def hang(_c: FakeContainer, _timeout: float | None) -> int:
                raise TimeoutError("Read timed out")

            container.wait_hook = hang

    client = FakeDockerClient(container_customizer=customizer)
    cfg = SandboxConfig(runs_root=tmp_path / "runs", timeout_seconds=1.0)
    result = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-to",
        claim="slow",
        config=cfg,
        docker_client=client,
    )

    assert result.timed_out is True
    assert result.output_limit_exceeded is False
    assert result.failure_reason == "timeout"
    assert result.exit_code == 124
    phase_b_c = next(
        c
        for c in client.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_c.killed is True
    assert all(c.removed for c in client.created_containers)
    assert all(v.removed for v in client.created_volumes)
    assert client.removed_images == [result.plan.phase_b_image_tag]

    status = json.loads(result.status_path.read_text(encoding="utf-8"))
    assert status["outcome"] == "timed_out"
    assert status["reason"] == "timeout"


def test_cleanup_runs_on_phase_a_failure_and_crash(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path)

    def fail_phase_a(container: FakeContainer) -> None:
        if container.kwargs.get("labels", {}).get("mesh.phase") == "phase_a":
            container.exit_code = 2

    client_a = FakeDockerClient(container_customizer=fail_phase_a)
    with pytest.raises(PhaseAFailedError):
        run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id="job-fail-a",
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / "runs1"),
            docker_client=client_a,
        )
    assert all(c.removed for c in client_a.created_containers)
    assert all(n.removed for n in client_a.created_networks)
    assert all(v.removed for v in client_a.created_volumes)
    assert (tmp_path / "runs1" / "job-fail-a" / "runs" / "c1" / "0" / "stdout.txt").is_file()

    def crash_phase_b(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            def crash(_c: FakeContainer, _t: float | None) -> int:
                raise APIError("daemon crashed")

            container.wait_hook = crash

    client_b = FakeDockerClient(container_customizer=crash_phase_b)
    with pytest.raises(APIError):
        run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id="job-crash-b",
            claim="c2",
            config=SandboxConfig(runs_root=tmp_path / "runs2"),
            docker_client=client_b,
        )
    assert all(c.removed for c in client_b.created_containers)
    assert all(n.removed for n in client_b.created_networks)
    assert all(v.removed for v in client_b.created_volumes)
    assert len(client_b.removed_images) == 1


def test_rejects_unsupported_python_and_path_traversal(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path, with_reqs=False)
    bad_plan = InstallPlan(
        strategy="none",
        detected_files=(),
        primary_file=None,
        python_version=None,
        base_image=None,
        python_requires=">=3.13",
        unsupported_python=True,
        dependencies=(),
        install_commands=(),
    )
    with pytest.raises(UnsupportedEnvironmentError):
        build_sandbox_plan(
            repo,
            ["python", "eval.py"],
            job_id="j1",
            claim="c1",
            install_plan=bad_plan,
        )
    with pytest.raises(ConfigValidationError):
        build_sandbox_plan(
            repo,
            ["python", "eval.py"],
            job_id="../escape",
            claim="c1",
        )


def test_stderr_cap_exceeded_kills_container_immediately(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.log_factory = lambda _c: iter([(None, b"err-" * 30)])

    client = FakeDockerClient(container_customizer=customizer)
    cfg = SandboxConfig(runs_root=tmp_path / "runs", max_output_bytes=16)
    result = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-err-cap",
        claim="errflood",
        config=cfg,
        docker_client=client,
    )

    assert result.output_limit_exceeded is True
    assert result.timed_out is False
    assert result.failure_reason == "output_limit_exceeded"
    assert result.stderr_truncated is True
    assert result.stderr_bytes == 16
    phase_b_c = next(
        c
        for c in client.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_c.killed is True


def test_run_in_sandbox_emits_events_in_exact_order(tmp_path: Path) -> None:
    import time

    repo = _make_sample_repo(tmp_path)

    def _customizer(container: FakeContainer) -> None:
        name = container.name
        if "phase-a" in name:
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b"torch==2.3.1\n"
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif "phase-b" in name:
            container.stats_snapshots = [
                {
                    "memory_stats": {"usage": 64 * 1024 * 1024, "max_usage": 64 * 1024 * 1024},
                    "cpu_stats": {
                        "cpu_usage": {"total_usage": 200_000_000, "percpu_usage": [100_000_000]},
                        "system_cpu_usage": 1_000_000_000,
                        "online_cpus": 1,
                    },
                    "precpu_stats": {
                        "cpu_usage": {"total_usage": 100_000_000},
                        "system_cpu_usage": 500_000_000,
                    },
                }
            ]

            def _logs(c: FakeContainer) -> list[tuple[bytes | None, bytes | None]]:
                time.sleep(0.15)
                return [(b"Test acc: 0.912\n", None)]

            container.log_factory = _logs

    client = FakeDockerClient(container_customizer=_customizer)
    seen: list[tuple[str, dict[str, Any]]] = []
    res = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-ev-sb",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs", timeout_seconds=30.0),
        docker_client=client,
        event_callback=lambda t, pl: seen.append((t, pl)),
        sample_interval_seconds=0.05,
    )
    assert res.exit_code == 0
    types = [t for t, _ in seen]
    assert types[:3] == ["claim_started", "phase_started", "phase_started"]
    assert seen[0][1] == {"argv": ["python", "eval.py"]}
    assert seen[1][1] == {"phase": "A_install", "network": "allowlist"}
    assert seen[2][1] == {"phase": "B_run", "network": "none"}
    assert "resource_sample" in types
    sample_payload = next(pl for t, pl in seen if t == "resource_sample")
    assert set(sample_payload.keys()) == {"cpu_pct", "mem_mb", "elapsed_s", "timeout_s"}
