# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Offline unit tests for the Stage 2 two-phase Docker sandbox runner."""

from __future__ import annotations

import contextlib
import inspect
import io
import json
import struct
import tarfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import requests
from docker import APIClient, DockerClient
from docker.constants import DEFAULT_DOCKER_API_VERSION
from docker.errors import APIError, DeprecatedMethod, ImageNotFound, NotFound
from docker.models.containers import Container, ContainerCollection, _create_container_args
from docker.models.images import ImageCollection
from docker.models.networks import Network
from docker.models.volumes import Volume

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
    SandboxError,
    UnsupportedEnvironmentError,
    build_sandbox_plan,
    is_allowlisted_url,
    run_in_sandbox,
    validate_artifact_spec,
    validate_container_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _tar_bytes_for_mapping(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for arcname, data in sorted(entries.items()):
            info = tarfile.TarInfo(name=arcname)
            info.size = len(data)
            info.mode = 0o644
            info.uid = 10001
            info.gid = 10001
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _tar_bytes_for_file(arcname: str, data: bytes) -> bytes:
    return _tar_bytes_for_mapping({arcname: data})


def _bind_sdk(sdk_callable: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """Bind arguments against a real Docker SDK signature without daemon access."""
    sig = inspect.signature(sdk_callable)
    bound = sig.bind(None, *args, **kwargs)
    bound.apply_defaults()
    args_dict = dict(bound.arguments)
    args_dict.pop("self", None)
    return args_dict


def _validate_containers_create_args(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Validate ContainerCollection.create args against docker==7.2.0 forwarding rules."""
    bound = inspect.signature(ContainerCollection.create).bind(None, *args, **kwargs)
    bound.apply_defaults()
    arguments = dict(bound.arguments)
    arguments.pop("self", None)
    extra = dict(arguments.pop("kwargs", {}))
    extra["image"] = arguments["image"]
    extra["command"] = arguments["command"]
    extra["version"] = DEFAULT_DOCKER_API_VERSION
    # Isolated test-only use of docker==7.2.0 _create_container_args to validate
    # RUN_CREATE_KWARGS, RUN_HOST_CONFIG_KWARGS, and HostConfig transformations.
    create_kwargs = _create_container_args(dict(extra))
    inspect.signature(APIClient.create_container).bind(None, **create_kwargs)
    merged = dict(extra)
    merged.pop("version", None)
    return merged


@dataclass
class FakeImage:
    id: str
    tags: list[str] = field(default_factory=list)
    attrs: dict[str, Any] = field(default_factory=dict)


class _FakeAttachStream:
    """Closeable iterator mirroring Docker SDK CancellableStream lifecycle."""

    def __init__(
        self,
        generator: Iterator[Any],
        on_close: Callable[[], None] | None = None,
    ) -> None:
        self._gen = generator
        self._on_close = on_close
        self.closed = False
        self.closed_event = threading.Event()

    def __iter__(self) -> _FakeAttachStream:
        return self

    def __next__(self) -> Any:
        if self.closed:
            raise StopIteration
        item = next(self._gen)
        if self.closed:
            raise StopIteration
        return item

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.closed_event.set()
            if hasattr(self._gen, "close"):
                with contextlib.suppress(ValueError):
                    self._gen.close()
            if self._on_close is not None:
                self._on_close()


@dataclass
class FakeVolume:
    name: str
    labels: dict[str, str]
    removed: bool = False

    @property
    def id(self) -> str:
        return self.name

    def remove(self, *args: Any, **kwargs: Any) -> None:
        _bind_sdk(Volume.remove, *args, **kwargs)
        self.removed = True


@dataclass
class FakeNetwork:
    name: str
    driver: str
    internal: bool
    labels: dict[str, str]
    id: str = ""
    connected: list[tuple[Any, list[str] | None]] = field(default_factory=list)
    removed: bool = False

    def __post_init__(self) -> None:
        if not self.id:
            self.id = f"net-{self.name}"

    def connect(self, *args: Any, **kwargs: Any) -> None:
        if not args and "container" not in kwargs:
            raise TypeError("Network.connect() missing required positional argument: 'container'")
        container = args[0] if args else kwargs["container"]
        rest_args = args[1:] if args else ()
        rest_kwargs = dict(kwargs)
        if not args:
            rest_kwargs.pop("container")
        cid = container.id if hasattr(container, "id") else str(container)
        bound = _bind_sdk(
            APIClient.connect_container_to_network, cid, self.id, *rest_args, **rest_kwargs
        )
        self.connected.append((container, bound.get("aliases")))

    def remove(self, *args: Any, **kwargs: Any) -> None:
        _bind_sdk(Network.remove, *args, **kwargs)
        self.removed = True


@dataclass
class FakeContainer:
    kwargs: dict[str, Any]
    client: FakeDockerClient
    id: str = ""
    log_factory: Callable[[FakeContainer], Iterable[tuple[bytes | None, bytes | None]]] | None = (
        None
    )
    files_out: dict[str, bytes] = field(default_factory=dict)
    stats_snapshots: list[dict[str, Any]] = field(default_factory=list)
    exit_code: int = 0
    oom_killed: bool = False
    wait_hook: Callable[[FakeContainer, float | None], int] | None = None
    started: bool = False
    killed: bool = False
    removed: bool = False
    reload_calls: int = 0
    archives_put: list[tuple[str, bytes]] = field(default_factory=list)
    attach_error: BaseException | None = None
    start_error: BaseException | None = None
    drop_output_if_started_before_attach: bool = False
    attach_calls: list[dict[str, Any]] = field(default_factory=list)
    attach_streams: list[_FakeAttachStream] = field(default_factory=list)
    lifecycle_events: list[str] = field(default_factory=list)
    attrs: dict[str, Any] = field(default_factory=dict)
    _done: threading.Event = field(default_factory=threading.Event)
    _stats_idx: int = 0
    _output_dropped: bool = False

    def __post_init__(self) -> None:
        if not self.id:
            self.id = f"fake-container-{len(self.client.created_containers) + 1:04d}"
        self._sync_attrs()

    def _sync_attrs(self) -> None:
        status = "exited" if self._done.is_set() else ("running" if self.started else "created")
        self.attrs = {
            "Id": self.id,
            "Name": f"/{self.name}",
            "Config": {
                "Tty": bool(self.kwargs.get("tty", False)),
                "Labels": dict(self.kwargs.get("labels") or {}),
            },
            "State": {
                "Status": status,
                "OOMKilled": self.oom_killed,
                "ExitCode": 137 if self.killed else self.exit_code,
            },
        }

    @property
    def name(self) -> str:
        return str(self.kwargs.get("name", ""))

    def reload(self, *args: Any, **kwargs: Any) -> None:
        _bind_sdk(Container.reload, *args, **kwargs)
        self.reload_calls += 1
        self._sync_attrs()

    def put_archive(self, *args: Any, **kwargs: Any) -> bool:
        bound = _bind_sdk(Container.put_archive, *args, **kwargs)
        dest_root = str(bound["path"]).rstrip("/") or "/"
        raw_arg = bound["data"]
        data = bytes(raw_arg.read()) if hasattr(raw_arg, "read") else bytes(raw_arg)
        self.archives_put.append((bound["path"], data))
        with (
            contextlib.suppress(tarfile.TarError, EOFError, OSError),
            tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf,
        ):
            for member in tf.getmembers():
                if not member.isreg():
                    continue
                extracted = tf.extractfile(member)
                payload = extracted.read() if extracted is not None else b""
                rel = member.name.removeprefix("./")
                if not rel:
                    continue
                full_path = f"/{rel}" if dest_root == "/" else f"{dest_root}/{rel}"
                self.files_out[full_path] = payload
        return True

    def get_archive(self, *args: Any, **kwargs: Any) -> tuple[list[bytes], dict[str, Any]]:
        bound = _bind_sdk(Container.get_archive, *args, **kwargs)
        path = bound["path"]
        if path in self.files_out:
            tar_data = _tar_bytes_for_file(Path(path).name, self.files_out[path])
            return [tar_data], {"name": Path(path).name, "size": len(self.files_out[path])}
        norm = path.rstrip("/")
        prefix = f"{norm}/"
        leaf = Path(norm).name or "root"
        dir_entries: dict[str, bytes] = {}
        for k, v in self.files_out.items():
            if k.startswith(prefix):
                rel = k[len(prefix) :]
                dir_entries[f"{leaf}/{rel}"] = v
        if dir_entries:
            tar_data = _tar_bytes_for_mapping(dir_entries)
            return [tar_data], {"name": leaf, "size": len(tar_data)}
        raise NotFound(f"not found: {path}")

    def start(self, *args: Any, **kwargs: Any) -> None:
        _bind_sdk(APIClient.start, self.id, *args, **kwargs)
        if args or kwargs:
            raise DeprecatedMethod(
                "Providing configuration in the start() method is no longer supported."
            )
        self.lifecycle_events.append("start")
        if self.start_error is not None:
            raise self.start_error
        self.started = True
        if self.drop_output_if_started_before_attach and not self.attach_calls:
            self._output_dropped = True
            self._done.set()
        self._sync_attrs()

    def kill(self, *args: Any, **kwargs: Any) -> None:
        _bind_sdk(Container.kill, *args, **kwargs)
        self.lifecycle_events.append("kill")
        self.killed = True
        self._done.set()
        self._sync_attrs()

    def remove(self, *args: Any, **kwargs: Any) -> None:
        _bind_sdk(APIClient.remove_container, self.id, *args, **kwargs)
        self.lifecycle_events.append("remove")
        self.removed = True

    def commit(self, *args: Any, **kwargs: Any) -> FakeImage:
        bound = _bind_sdk(APIClient.commit, self.id, *args, **kwargs)
        repository = bound.get("repository")
        tag = bound.get("tag")
        if repository and tag:
            full = f"{repository}:{tag}"
        elif repository:
            full = repository
        else:
            full = f"sha256:{self.id}"
        self.client.committed_images.append(full)
        img = FakeImage(
            id=f"sha256:{full}",
            tags=[full],
            attrs={"Id": f"sha256:{full}", "RepoTags": [full], "RepoDigests": []},
        )
        self.client._images[full] = img
        return img

    def logs(self, *args: Any, **kwargs: Any) -> Any:
        _bind_sdk(APIClient.logs, self.id, *args, **kwargs)
        raw_items = list(self.log_factory(self)) if self.log_factory is not None else []
        chunks: list[bytes] = []
        for out_chunk, err_chunk in raw_items:
            if out_chunk:
                chunks.append(out_chunk)
            if err_chunk:
                chunks.append(err_chunk)
        return iter(chunks) if kwargs.get("stream") else b"".join(chunks)

    def attach(self, *args: Any, **kwargs: Any) -> Any:
        bound = _bind_sdk(APIClient.attach, self.id, *args, **kwargs)
        bound.pop("container", None)
        self.lifecycle_events.append("attach")
        self.attach_calls.append(dict(bound))
        if self.attach_error is not None:
            raise self.attach_error

        want_stdout = bool(bound["stdout"])
        want_stderr = bool(bound["stderr"])
        stream = bool(bound["stream"])
        demux = bool(bound["demux"])

        def _demux_iter() -> Iterator[tuple[bytes | None, bytes | None]]:
            try:
                if self.log_factory is not None and not self._output_dropped:
                    for item in self.log_factory(self):
                        if isinstance(item, tuple) and len(item) == 2:
                            out_chunk, err_chunk = item
                        else:
                            out_chunk, err_chunk = item, None
                        filtered_out = out_chunk if want_stdout else None
                        filtered_err = err_chunk if want_stderr else None
                        yield (filtered_out, filtered_err)
            finally:
                self._done.set()
                self._sync_attrs()

        def _mux_iter() -> Iterator[bytes]:
            for out_chunk, err_chunk in _demux_iter():
                if out_chunk:
                    yield out_chunk
                if err_chunk:
                    yield err_chunk

        if stream:
            gen: Iterator[Any] = _demux_iter() if demux else _mux_iter()
            stream_obj = _FakeAttachStream(gen, on_close=self._done.set)
            self.attach_streams.append(stream_obj)
            return stream_obj

        items = list(_demux_iter())
        if demux:
            out_parts = [o for o, _ in items if o is not None]
            err_parts = [e for _, e in items if e is not None]
            return (
                b"".join(out_parts) if out_parts else None,
                b"".join(err_parts) if err_parts else None,
            )
        return b"".join((o or b"") + (e or b"") for o, e in items)

    def stats(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        _bind_sdk(APIClient.stats, self.id, *args, **kwargs)
        if not self.stats_snapshots:
            return {"memory_stats": {"usage": 1024}}
        idx = min(self._stats_idx, len(self.stats_snapshots) - 1)
        self._stats_idx += 1
        return self.stats_snapshots[idx]

    def wait(self, *args: Any, **kwargs: Any) -> dict[str, int]:
        bound = _bind_sdk(APIClient.wait, self.id, *args, **kwargs)
        self.lifecycle_events.append("wait")
        timeout = bound.get("timeout")
        if self.wait_hook is not None:
            code = self.wait_hook(self, timeout)
            return {"StatusCode": code}
        self._done.wait(timeout=2.0)
        return {"StatusCode": 137 if self.killed else self.exit_code}


class _ContainersAPI:
    def __init__(self, client: FakeDockerClient) -> None:
        self._client = client

    def create(self, *args: Any, **kwargs: Any) -> FakeContainer:
        validated = _validate_containers_create_args(*args, **kwargs)
        container = self._client.make_container(validated)
        self._client.created_containers.append(container)
        return container

    def get(self, *args: Any, **kwargs: Any) -> FakeContainer:
        bound = _bind_sdk(ContainerCollection.get, *args, **kwargs)
        cid = bound["container_id"]
        for c in self._client.created_containers:
            if c.id == cid or c.name == cid:
                return c
        raise NotFound(f"No such container: {cid}")


class _NetworksAPI:
    def __init__(self, client: FakeDockerClient) -> None:
        self._client = client

    def create(self, *args: Any, **kwargs: Any) -> FakeNetwork:
        bound = _bind_sdk(APIClient.create_network, *args, **kwargs)
        net = FakeNetwork(
            name=bound["name"],
            driver=bound["driver"] or "bridge",
            internal=bool(bound["internal"]),
            labels=dict(bound["labels"] or {}),
        )
        self._client.created_networks.append(net)
        return net


class _VolumesAPI:
    def __init__(self, client: FakeDockerClient) -> None:
        self._client = client

    def create(self, *args: Any, **kwargs: Any) -> FakeVolume:
        bound = _bind_sdk(APIClient.create_volume, *args, **kwargs)
        vol = FakeVolume(
            name=bound["name"] or f"anon-vol-{len(self._client.created_volumes) + 1}",
            labels=dict(bound["labels"] or {}),
        )
        self._client.created_volumes.append(vol)
        return vol


class _ImagesAPI:
    def __init__(self, client: FakeDockerClient) -> None:
        self._client = client

    def get(self, *args: Any, **kwargs: Any) -> FakeImage:
        bound = _bind_sdk(ImageCollection.get, *args, **kwargs)
        name = bound["name"]
        if name in self._client.missing_images:
            raise ImageNotFound(f"No such image: {name}")
        if name in self._client._images:
            return self._client._images[name]
        if not self._client.auto_register_base_images:
            raise ImageNotFound(f"No such image: {name}")
        digest = "sha256:" + "b" * 64
        img = FakeImage(
            id=digest,
            tags=[name],
            attrs={"Id": digest, "RepoTags": [name], "RepoDigests": [f"{name}@{digest}"]},
        )
        self._client._images[name] = img
        return img

    def remove(self, *args: Any, **kwargs: Any) -> None:
        bound = _bind_sdk(APIClient.remove_image, *args, **kwargs)
        image = bound["image"]
        self._client._images.pop(image, None)
        self._client.removed_images.append(image)


class FakeDockerClient:
    def __init__(
        self,
        container_customizer: Callable[[FakeContainer], None] | None = None,
        *,
        auto_register_base_images: bool = True,
    ) -> None:
        self.created_containers: list[FakeContainer] = []
        self.created_networks: list[FakeNetwork] = []
        self.created_volumes: list[FakeVolume] = []
        self.committed_images: list[str] = []
        self.removed_images: list[str] = []
        self.missing_images: set[str] = set()
        self._images: dict[str, FakeImage] = {}
        self.auto_register_base_images = auto_register_base_images
        self.closed = False
        self.close_calls = 0
        self.ping_calls = 0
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

    def ping(self, *args: Any, **kwargs: Any) -> bool:
        _bind_sdk(DockerClient.ping, *args, **kwargs)
        self.ping_calls += 1
        return True

    def close(self, *args: Any, **kwargs: Any) -> None:
        _bind_sdk(DockerClient.close, *args, **kwargs)
        self.closed = True
        self.close_calls += 1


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
        ".pypi.org",
        ".pythonhosted.org",
        ".huggingface.co",
        ".hf.co",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
        "codeload.github.com",
    }
    assert expected_hosts == allowlist_lines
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
    assert is_allowlisted_url(
        "https://objects.githubusercontent.com/github-production-release-asset/1"
    )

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


def test_fake_docker_sdk_rejects_logs_demux_and_invalid_args() -> None:
    client = FakeDockerClient()
    vol = client.volumes.create("test-vol", labels={"k": "v"})
    assert vol.name == "test-vol"
    net = client.networks.create("test-net", driver="bridge", internal=True)
    container = client.containers.create(
        image="mesh/sandbox-py311:latest",
        command=["python", "-c", "print(1)"],
        name="c-check",
        network_mode="none",
        read_only=True,
    )

    # 1. Old logs(demux=True) call is rejected just like real Docker SDK 7.2.0
    with pytest.raises(TypeError, match="demux"):
        container.logs(stdout=True, stderr=True, stream=True, follow=True, demux=True)

    # 2. attach(stdout=True, stderr=True, stream=True, logs=True, demux=True) is accepted
    stream = container.attach(stdout=True, stderr=True, stream=True, logs=True, demux=True)
    assert list(stream) == []
    stream.close()
    assert stream.closed is True

    # 3. Unsupported keyword arguments are rejected
    with pytest.raises(TypeError):
        container.attach(stdout=True, follow=True)
    with pytest.raises(TypeError):
        client.containers.create(image="mesh/sandbox-py311:latest", totally_bogus_kwarg=True)
    with pytest.raises(TypeError):
        client.networks.create(name="bad-net", bogus_opt=123)
    with pytest.raises(TypeError):
        net.connect(container, invalid_alias_kw=True)
    with pytest.raises(TypeError):
        client.volumes.create(name="bad-vol", unknown=True)
    with pytest.raises(TypeError):
        vol.remove(bad_flag=True)
    with pytest.raises(TypeError):
        container.wait(bad_timeout=1)
    with pytest.raises(TypeError):
        container.stats(bad_arg=True)
    with pytest.raises(TypeError):
        container.remove(bad_flag=True)
    with pytest.raises(TypeError):
        container.commit(bad_flag=True)
    with pytest.raises(TypeError):
        client.images.remove("tag", bogus=True)
    with pytest.raises(DeprecatedMethod):
        container.start(network_mode="none")

    # 4. Missing required arguments are rejected
    with pytest.raises(TypeError):
        client.containers.create()
    with pytest.raises(TypeError):
        client.networks.create()
    with pytest.raises(TypeError):
        net.connect()
    with pytest.raises(TypeError):
        container.put_archive("/repo")
    with pytest.raises(TypeError):
        container.get_archive()
    with pytest.raises(TypeError):
        client.images.get()
    with pytest.raises(TypeError):
        client.images.remove()

    # 5. Valid positional and keyword high-level SDK forms remain accepted
    net.connect(container, aliases=["alias1"])
    committed = container.commit(repository="mesh-phase-b-test", tag="latest")
    assert committed.id == "sha256:mesh-phase-b-test:latest"
    assert client.images.get("mesh-phase-b-test:latest") is committed
    client.images.remove("mesh-phase-b-test:latest", force=True)
    assert client.ping() is True
    client.close()
    assert client.closed is True


def test_attach_handles_none_empty_bytes_and_separate_streams(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b"pytest==8.3.0\n"
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.log_factory = lambda _c: iter(
                [
                    (None, None),
                    (b"", b""),
                    (b"", None),
                    (None, b""),
                    (b"out-one\n", None),
                    (None, b"err-one\n"),
                    (b"out-two\n", None),
                ]
            )

    client = FakeDockerClient(container_customizer=customizer)
    result = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-demux",
        claim="demux-c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
        docker_client=client,
    )

    assert result.exit_code == 0
    assert result.stdout_path.read_bytes() == b"out-one\nout-two\n"
    assert result.stderr_path.read_bytes() == b"err-one\n"
    assert result.stdout_bytes == len(b"out-one\nout-two\n")
    assert result.stderr_bytes == len(b"err-one\n")
    assert result.stdout_truncated is False
    assert result.stderr_truncated is False
    assert result.image_digest == "sha256:" + "b" * 64

    phase_b_c = next(
        c
        for c in client.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_c.attach_calls == [
        {"stdout": True, "stderr": True, "stream": True, "logs": True, "demux": True}
    ]
    assert len(phase_b_c.attach_streams) == 1
    assert phase_b_c.attach_streams[0].closed is True
    # Injected docker_client must NOT be closed by run_in_sandbox
    assert client.closed is False


def test_attach_stream_closed_on_output_limit_and_stream_error(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    # Case 1: early break due to output limit closes stream
    def cap_customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.log_factory = lambda _c: iter(
                [(b"0123456789abcdef", None), (b"more-bytes", None)]
            )

    client_cap = FakeDockerClient(container_customizer=cap_customizer)
    res_cap = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-stream-cap",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs1", max_output_bytes=10),
        docker_client=client_cap,
    )
    assert res_cap.output_limit_exceeded is True
    assert res_cap.exit_code == 137
    phase_b_cap = next(
        c
        for c in client_cap.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert len(phase_b_cap.attach_streams) == 1
    assert phase_b_cap.attach_streams[0].closed is True

    # Case 2: streaming exception closes stream and propagates original error
    def err_customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":

            def broken_gen(_c: FakeContainer) -> Iterable[tuple[bytes | None, bytes | None]]:
                yield (b"partial\n", None)
                raise RuntimeError("stream socket broken")

            container.log_factory = broken_gen

    client_err = FakeDockerClient(container_customizer=err_customizer)
    with pytest.raises(RuntimeError, match="stream socket broken"):
        run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id="job-stream-err",
            claim="c2",
            config=SandboxConfig(runs_root=tmp_path / "runs2"),
            docker_client=client_err,
        )
    phase_b_err = next(
        c
        for c in client_err.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert len(phase_b_err.attach_streams) == 1
    assert phase_b_err.attach_streams[0].closed is True
    assert all(c.removed for c in client_err.created_containers)
    assert all(v.removed for v in client_err.created_volumes)


def test_wait_timeout_vs_unrelated_connection_and_api_errors(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def _run_with_wait_exc(
        job_id: str,
        exc_factory: Callable[[], BaseException],
        *,
        timeout_seconds: float,
        sleep_before_raise: float = 0.0,
    ) -> tuple[Any, FakeDockerClient]:
        def customizer(container: FakeContainer) -> None:
            phase = container.kwargs.get("labels", {}).get("mesh.phase")
            if phase == "phase_a":
                container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
                container.files_out["/cache/.manifest.json"] = b"{}"
            elif phase == "phase_b":

                def hook(_c: FakeContainer, _t: float | None) -> int:
                    if sleep_before_raise > 0:
                        time.sleep(sleep_before_raise)
                    raise exc_factory()

                container.wait_hook = hook

        client = FakeDockerClient(container_customizer=customizer)
        res = run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id=job_id,
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / job_id, timeout_seconds=timeout_seconds),
            docker_client=client,
        )
        return res, client

    # 1. requests.exceptions.ReadTimeout (even without "timed out" wording) -> timeout
    res_rt, client_rt = _run_with_wait_exc(
        "job-rt",
        lambda: requests.exceptions.ReadTimeout("socket wait expired"),
        timeout_seconds=10.0,
    )
    assert res_rt.timed_out is True
    assert res_rt.exit_code == 124
    assert all(c.removed for c in client_rt.created_containers)

    # 2. ConnectionError wrapping timeout after elapsed >= timeout -> timeout fallback
    res_ce_to, _ = _run_with_wait_exc(
        "job-ce-to",
        lambda: requests.exceptions.ConnectionError("read failure on wait"),
        timeout_seconds=0.05,
        sleep_before_raise=0.08,
    )
    assert res_ce_to.timed_out is True
    assert res_ce_to.exit_code == 124

    # 3. Unrelated ConnectionError("Connection refused") AFTER elapsed >= timeout -> NOT timeout
    with pytest.raises(requests.exceptions.ConnectionError, match="Connection refused"):
        _run_with_wait_exc(
            "job-ce-refused",
            lambda: requests.exceptions.ConnectionError("Connection refused"),
            timeout_seconds=0.05,
            sleep_before_raise=0.08,
        )

    # 4. APIError AFTER elapsed >= timeout -> NOT timeout
    with pytest.raises(APIError, match="daemon internal error"):
        _run_with_wait_exc(
            "job-api-err",
            lambda: APIError("daemon internal error"),
            timeout_seconds=0.05,
            sleep_before_raise=0.08,
        )


def test_oom_killed_reload_and_owned_client_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.exit_code = 137
            container.oom_killed = True

    owned_client = FakeDockerClient(container_customizer=customizer)
    monkeypatch.setattr(sandbox_mod.docker, "from_env", lambda: owned_client)

    result = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-oom-owned",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
    )

    assert result.exit_code == 137
    assert result.oom_killed is True
    assert owned_client.closed is True
    assert owned_client.close_calls == 1
    phase_b_c = next(
        c
        for c in owned_client.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_c.reload_calls == 1
    assert all(c.removed for c in owned_client.created_containers)
    assert all(n.removed for n in owned_client.created_networks)
    assert all(v.removed for v in owned_client.created_volumes)
    assert owned_client.removed_images == [result.plan.phase_b_image_tag]


def _assert_no_leaked_threads(baseline_ids: set[int]) -> None:
    leaked = [
        t
        for t in threading.enumerate()
        if t.ident is not None and t.ident not in baseline_ids and t.is_alive()
    ]
    assert leaked == [], f"Leaked background threads: {leaked!r}"


def test_attach_established_before_start_for_both_phases(tmp_path: Path) -> None:
    baseline_threads = {t.ident for t in threading.enumerate() if t.ident is not None}
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        container.drop_output_if_started_before_attach = True
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
            container.log_factory = lambda _c: iter([(b"phase-a-ok\n", None)])
            container.wait_hook = lambda _c, _t: 0
        elif phase == "phase_b":
            container.log_factory = lambda _c: iter([(b"IMMEDIATE_EXIT_OK\n", None)])
            container.wait_hook = lambda _c, _t: 0

    client = FakeDockerClient(container_customizer=customizer)
    result = run_in_sandbox(
        repo,
        ["/opt/venv/bin/python", "-c", "print('IMMEDIATE_EXIT_OK')"],
        job_id="job-attach-order",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
        docker_client=client,
    )

    assert result.exit_code == 0
    assert result.stdout_path.read_text(encoding="utf-8") == "IMMEDIATE_EXIT_OK\n"
    assert result.stderr_path.read_text(encoding="utf-8") == ""
    assert result.phase_a_stdout_path.read_text(encoding="utf-8") == "phase-a-ok\n"
    assert result.stdout_bytes == len(b"IMMEDIATE_EXIT_OK\n")

    for phase_name in ("phase_a", "phase_b"):
        c = next(
            item
            for item in client.created_containers
            if item.kwargs.get("labels", {}).get("mesh.phase") == phase_name
        )
        assert c.lifecycle_events[:2] == ["attach", "start"]
        assert c.attach_calls == [
            {"stdout": True, "stderr": True, "stream": True, "logs": True, "demux": True}
        ]
    _assert_no_leaked_threads(baseline_threads)


@pytest.mark.parametrize(
    ("chunks", "expected_out", "expected_err"),
    [
        ([(b"IMMEDIATE_STDOUT\n", None)], b"IMMEDIATE_STDOUT\n", b""),
        ([(None, b"IMMEDIATE_STDERR\n")], b"", b"IMMEDIATE_STDERR\n"),
        ([], b"", b""),
        ([(None, None), (b"", b"")], b"", b""),
    ],
)
def test_immediate_exit_stdout_stderr_and_legitimate_empty_output(
    tmp_path: Path,
    chunks: list[tuple[bytes | None, bytes | None]],
    expected_out: bytes,
    expected_err: bytes,
) -> None:
    baseline_threads = {t.ident for t in threading.enumerate() if t.ident is not None}
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.drop_output_if_started_before_attach = True
            container.log_factory = lambda _c: iter(chunks)
            container.wait_hook = lambda _c, _t: 0

    client = FakeDockerClient(container_customizer=customizer)
    result = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-imm",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
        docker_client=client,
    )

    assert result.exit_code == 0
    assert result.failure_reason is None
    assert result.stdout_path.read_bytes() == expected_out
    assert result.stderr_path.read_bytes() == expected_err
    assert result.stdout_bytes == len(expected_out)
    assert result.stderr_bytes == len(expected_err)
    _assert_no_leaked_threads(baseline_threads)


def test_multiple_chunks_independent_streams_without_duplication(tmp_path: Path) -> None:
    baseline_threads = {t.ident for t in threading.enumerate() if t.ident is not None}
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.log_factory = lambda _c: iter(
                [
                    (b"out-1|", None),
                    (None, b"err-1|"),
                    (b"out-2|", b"err-2|"),
                    (None, None),
                    (b"out-3\n", b"err-3\n"),
                ]
            )

    client = FakeDockerClient(container_customizer=customizer)
    result = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-multi",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
        docker_client=client,
    )

    assert result.exit_code == 0
    assert result.stdout_path.read_bytes() == b"out-1|out-2|out-3\n"
    assert result.stderr_path.read_bytes() == b"err-1|err-2|err-3\n"
    assert result.stdout_bytes == len(b"out-1|out-2|out-3\n")
    assert result.stderr_bytes == len(b"err-1|err-2|err-3\n")
    _assert_no_leaked_threads(baseline_threads)


def test_delayed_stream_completion_after_wait_completes_before_return(tmp_path: Path) -> None:
    baseline_threads = {t.ident for t in threading.enumerate() if t.ident is not None}
    repo = _make_sample_repo(tmp_path, with_reqs=False)
    wait_returned = threading.Event()

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":

            def delayed_logs(c: FakeContainer) -> Iterable[tuple[bytes | None, bytes | None]]:
                assert wait_returned.wait(timeout=2.0)
                time.sleep(0.05)
                assert c.removed is False
                yield (b"delayed-out-1\n", None)
                time.sleep(0.05)
                yield (b"delayed-out-2\n", b"delayed-err\n")

            def fast_wait(_c: FakeContainer, _t: float | None) -> int:
                wait_returned.set()
                return 0

            container.log_factory = delayed_logs
            container.wait_hook = fast_wait

    client = FakeDockerClient(container_customizer=customizer)
    result = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-delayed-drain",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs"),
        docker_client=client,
    )

    assert result.exit_code == 0
    assert result.stdout_path.read_bytes() == b"delayed-out-1\ndelayed-out-2\n"
    assert result.stderr_path.read_bytes() == b"delayed-err\n"
    assert result.stdout_bytes == len(b"delayed-out-1\ndelayed-out-2\n")
    assert result.stderr_bytes == len(b"delayed-err\n")
    phase_b_c = next(
        c
        for c in client.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_c.lifecycle_events.index("wait") < phase_b_c.lifecycle_events.index("remove")
    _assert_no_leaked_threads(baseline_threads)


def test_stream_draining_timeout_raises_closes_stream_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline_threads = {t.ident for t in threading.enumerate() if t.ident is not None}
    repo = _make_sample_repo(tmp_path, with_reqs=False)
    monkeypatch.setattr(sandbox_mod, "DEFAULT_STREAM_DRAIN_TIMEOUT_SECONDS", 0.1)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":

            def stuck_logs(c: FakeContainer) -> Iterable[tuple[bytes | None, bytes | None]]:
                yield (b"before-hang\n", None)
                c.attach_streams[0].closed_event.wait(timeout=5.0)

            container.log_factory = stuck_logs
            container.wait_hook = lambda _c, _t: 0

    client = FakeDockerClient(container_customizer=customizer)
    with pytest.raises(SandboxError, match="Timed out draining container output stream"):
        run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id="job-drain-timeout",
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / "runs"),
            docker_client=client,
        )

    phase_b_c = next(
        c
        for c in client.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_c.attach_streams[0].closed is True
    assert all(c.removed for c in client.created_containers)
    assert all(v.removed for v in client.created_volumes)
    assert client.removed_images == [client.committed_images[0]]
    _assert_no_leaked_threads(baseline_threads)


def test_worker_thread_struct_error_propagates_and_cleans_up(tmp_path: Path) -> None:
    baseline_threads = {t.ident for t in threading.enumerate() if t.ident is not None}
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":

            def corrupt_frame(_c: FakeContainer) -> Iterable[tuple[bytes | None, bytes | None]]:
                yield (b"partial\n", None)
                raise struct.error("unpack requires a buffer of 8 bytes")

            container.log_factory = corrupt_frame
            container.wait_hook = lambda _c, _t: 0

    client = FakeDockerClient(container_customizer=customizer)
    with pytest.raises(struct.error, match="8 bytes"):
        run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id="job-struct-err",
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / "runs"),
            docker_client=client,
        )

    assert all(c.removed for c in client.created_containers)
    assert all(v.removed for v in client.created_volumes)
    assert len(client.removed_images) == 1
    _assert_no_leaked_threads(baseline_threads)


def test_cleanup_after_attachment_or_start_failure_no_leaked_threads(tmp_path: Path) -> None:
    baseline_threads = {t.ident for t in threading.enumerate() if t.ident is not None}
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    # 1. attach() fails -> container.start() never called, resources cleaned up
    def attach_fail_customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.attach_error = APIError("attach rejected")

    client_attach = FakeDockerClient(container_customizer=attach_fail_customizer)
    with pytest.raises(APIError, match="attach rejected"):
        run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id="job-attach-fail",
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / "runs1"),
            docker_client=client_attach,
        )
    phase_b_attach = next(
        c
        for c in client_attach.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_attach.started is False
    assert phase_b_attach.lifecycle_events == ["attach", "remove"]
    assert all(c.removed for c in client_attach.created_containers)
    assert all(v.removed for v in client_attach.created_volumes)
    assert len(client_attach.removed_images) == 1

    # 2. start() fails after attach() -> attach stream closed and resources cleaned up
    def start_fail_customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.start_error = APIError("start rejected")

    client_start = FakeDockerClient(container_customizer=start_fail_customizer)
    with pytest.raises(APIError, match="start rejected"):
        run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id="job-start-fail",
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / "runs2"),
            docker_client=client_start,
        )
    phase_b_start = next(
        c
        for c in client_start.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_start.attach_streams[0].closed is True
    assert all(c.removed for c in client_start.created_containers)
    assert all(v.removed for v in client_start.created_volumes)
    assert len(client_start.removed_images) == 1
    _assert_no_leaked_threads(baseline_threads)


def test_timeout_and_wait_crash_close_stream_with_no_leaked_threads(tmp_path: Path) -> None:
    baseline_threads = {t.ident for t in threading.enumerate() if t.ident is not None}
    repo = _make_sample_repo(tmp_path, with_reqs=False)

    # 1. Execution timeout while stream is still open waiting for EOF
    def to_customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":

            def open_stream(c: FakeContainer) -> Iterable[tuple[bytes | None, bytes | None]]:
                yield (b"partial-before-timeout\n", None)
                c.attach_streams[0].closed_event.wait(timeout=5.0)

            container.log_factory = open_stream
            container.wait_hook = lambda _c, _t: (_ for _ in ()).throw(
                TimeoutError("Read timed out")
            )

    client_to = FakeDockerClient(container_customizer=to_customizer)
    res_to = run_in_sandbox(
        repo,
        ["python", "eval.py"],
        job_id="job-to-stream",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs1", timeout_seconds=1.0),
        docker_client=client_to,
    )
    assert res_to.timed_out is True
    assert res_to.exit_code == 124
    assert b"partial-before-timeout\n" in res_to.stdout_path.read_bytes()
    phase_b_to = next(
        c
        for c in client_to.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_to.attach_streams[0].closed is True

    # 2. Unrelated wait() APIError while stream is still open
    def crash_customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b""
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":

            def open_stream(c: FakeContainer) -> Iterable[tuple[bytes | None, bytes | None]]:
                c.attach_streams[0].closed_event.wait(timeout=5.0)
                return iter(())

            container.log_factory = open_stream
            container.wait_hook = lambda _c, _t: (_ for _ in ()).throw(
                APIError("wait socket crashed")
            )

    client_crash = FakeDockerClient(container_customizer=crash_customizer)
    with pytest.raises(APIError, match="wait socket crashed"):
        run_in_sandbox(
            repo,
            ["python", "eval.py"],
            job_id="job-wait-crash",
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / "runs2", timeout_seconds=1.0),
            docker_client=client_crash,
        )
    phase_b_crash = next(
        c
        for c in client_crash.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    assert phase_b_crash.attach_streams[0].closed is True
    _assert_no_leaked_threads(baseline_threads)
