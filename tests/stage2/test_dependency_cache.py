# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Offline unit and security regression tests for Stage 2 dependency caching."""

from __future__ import annotations

import concurrent.futures
import gc
import gzip
import hashlib
import io
import json
import tarfile
import time
from pathlib import Path
from typing import Any

import pytest
from docker.errors import APIError
from test_sandbox import FakeContainer, FakeDockerClient, _tar_bytes_for_mapping

from mesh.contracts import ClaimsFile, RunConfig, VerdictKind
from mesh.runner import (
    ArtifactSpec,
    CacheCorruptionError,
    CheckoutResult,
    ConfigValidationError,
    DependencyCache,
    SandboxClaimRunner,
    SandboxConfig,
    build_sandbox_plan,
    compute_cache_key,
    detect_env,
    run_in_sandbox,
)
from mesh.runner import cache as cache_mod
from mesh.runner.cache import normalize_and_validate_tar

FIXTURES_CLAIMS_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "claims.json"


def _make_repo(tmp_path: Path, name: str = "repo", *, reqs: str = "packaging==24.2\n") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "eval.py").write_text("print('Test acc: 0.912')\n", encoding="utf-8")
    (repo / "requirements.txt").write_text(reqs, encoding="utf-8")
    return repo


def _sample_venv_tar(*, with_pkg: bool = True) -> bytes:
    files = {
        "venv/.mesh_pip_freeze.txt": b"packaging==24.2\n",
        "venv/bin/activate": b"# activate\n",
    }
    if with_pkg:
        files["venv/lib/python3.11/site-packages/packaging/__init__.py"] = b"__version__ = '24.2'\n"
    return _tar_bytes_for_mapping(files)


def _sample_cache_tar(relpath: str = "weights.bin", payload: bytes = b"model-bytes") -> bytes:
    digest = hashlib.sha256(payload).hexdigest()
    manifest = {
        relpath: {
            "url": f"https://huggingface.co/org/repo/resolve/main/{relpath}",
            "sha256": digest,
            "size_bytes": len(payload),
        }
    }
    return _tar_bytes_for_mapping(
        {
            f"cache/{relpath}": payload,
            "cache/.manifest.json": json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"),
        }
    )


def test_cache_key_accounts_for_all_isolation_inputs_and_never_executes_repo_code(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "pwned_on_host.txt"
    repo_a = tmp_path / "repo_a"
    repo_a.mkdir()
    (repo_a / "eval.py").write_text("print('Test acc: 0.912')\n", encoding="utf-8")
    (repo_a / "setup.py").write_text(
        "from setuptools import setup\n"
        f"open({str(marker)!r}, 'w').write('executed')\n"
        "setup(name='hostile', python_requires='>=3.11', install_requires=['packaging==24.2'])\n",
        encoding="utf-8",
    )
    repo_b = tmp_path / "repo_b"
    repo_b.mkdir()
    (repo_b / "eval.py").write_text("print('Test acc: 0.500')\n", encoding="utf-8")
    (repo_b / "setup.py").write_text(
        (repo_a / "setup.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    plan_a = detect_env(repo_a)
    plan_b = detect_env(repo_b)
    assert not marker.exists(), "Static detection must never execute setup.py on the host"

    key_a, _ = compute_cache_key(
        repo_dir=repo_a,
        install_plan=plan_a,
        base_image="mesh/sandbox-py311:latest",
        base_image_digest="sha256:" + "1" * 64,
        platform_tag="linux/amd64",
    )
    assert not marker.exists(), "compute_cache_key must never execute setup.py on the host"

    # Cross-project isolation: different repo source / contents must never collide
    key_b, _ = compute_cache_key(
        repo_dir=repo_b,
        install_plan=plan_b,
        base_image="mesh/sandbox-py311:latest",
        base_image_digest="sha256:" + "1" * 64,
        platform_tag="linux/amd64",
    )
    assert key_a != key_b

    # Same pinned repo source + commit copied to different temp dir -> identical cache key
    repo_a_copy = tmp_path / "other_checkout_dir" / "repo_a"
    repo_a_copy.parent.mkdir(parents=True)
    repo_a_copy.mkdir()
    (repo_a_copy / "eval.py").write_text((repo_a / "eval.py").read_text(), encoding="utf-8")
    (repo_a_copy / "setup.py").write_text((repo_a / "setup.py").read_text(), encoding="utf-8")
    k_pin_1, _ = compute_cache_key(
        repo_dir=repo_a,
        install_plan=plan_a,
        base_image="mesh/sandbox-py311:latest",
        base_image_digest="sha256:" + "1" * 64,
        repo_revision="a" * 40,
        repo_source="https://github.com/org/repo_a.git",
        platform_tag="linux/amd64",
    )
    k_pin_2, _ = compute_cache_key(
        repo_dir=repo_a_copy,
        install_plan=plan_a,
        base_image="mesh/sandbox-py311:latest",
        base_image_digest="sha256:" + "1" * 64,
        repo_revision="a" * 40,
        repo_source="https://github.com/org/repo_a.git",
        platform_tag="linux/amd64",
    )
    assert k_pin_1 == k_pin_2

    # Invalidation dimensions
    variants = [
        compute_cache_key(
            repo_dir=repo_a,
            install_plan=plan_a,
            base_image="mesh/sandbox-py311:latest",
            base_image_digest="sha256:" + "1" * 64,
            repo_revision="b" * 40,  # revision changed
            repo_source="https://github.com/org/repo_a.git",
            platform_tag="linux/amd64",
        )[0],
        compute_cache_key(
            repo_dir=repo_a,
            install_plan=plan_a,
            base_image="mesh/sandbox-py311:latest",
            base_image_digest="sha256:" + "2" * 64,  # base image digest changed
            repo_revision="a" * 40,
            repo_source="https://github.com/org/repo_a.git",
            platform_tag="linux/amd64",
        )[0],
        compute_cache_key(
            repo_dir=repo_a,
            install_plan=plan_a,
            base_image="mesh/sandbox-py311:latest",
            base_image_digest="sha256:" + "1" * 64,
            repo_revision="a" * 40,
            repo_source="https://github.com/org/repo_a.git",
            platform_tag="linux/arm64",  # platform changed
        )[0],
        compute_cache_key(
            repo_dir=repo_a,
            install_plan=plan_a,
            base_image="mesh/sandbox-py311:latest",
            base_image_digest="sha256:" + "1" * 64,
            repo_revision="a" * 40,
            repo_source="https://github.com/org/repo_a.git",
            platform_tag="linux/amd64",
            artifacts=(("https://huggingface.co/a/b/resolve/main/w.bin", "w.bin", None),),
        )[0],
        compute_cache_key(
            repo_dir=repo_a,
            install_plan=plan_a,
            base_image="mesh/sandbox-py311:latest",
            base_image_digest="sha256:" + "1" * 64,
            repo_revision="a" * 40,
            repo_source="https://github.com/org/repo_a.git",
            platform_tag="linux/amd64",
            allowlist_hosts=("pypi.org",),  # allowlist changed
        )[0],
    ]
    assert all(v != k_pin_1 for v in variants)

    # Python version change invalidates key
    plan_312 = detect_env(_make_repo(tmp_path, "repo_312"))
    k_311, _ = compute_cache_key(
        repo_dir=tmp_path / "repo_312",
        install_plan=plan_312,
        base_image="mesh/sandbox-py310:latest",
        base_image_digest="sha256:" + "1" * 64,
    )
    (tmp_path / "repo_312" / "pyproject.toml").write_text(
        '[project]\nname="x"\nrequires-python=">=3.12,<3.13"\n',
        encoding="utf-8",
    )
    plan_312_updated = detect_env(tmp_path / "repo_312")
    k_312, _ = compute_cache_key(
        repo_dir=tmp_path / "repo_312",
        install_plan=plan_312_updated,
        base_image="mesh/sandbox-py312:latest",
        base_image_digest="sha256:" + "1" * 64,
    )
    assert k_311 != k_312


def test_cache_store_lookup_invalidation_and_immutability(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    plan = detect_env(repo)
    cache_dir = tmp_path / "cache"
    cache = DependencyCache(cache_dir)

    key, inputs = compute_cache_key(
        repo_dir=repo,
        install_plan=plan,
        base_image="mesh/sandbox-py310:latest",
        base_image_digest="sha256:" + "a" * 64,
        platform_tag="linux/amd64",
    )
    payload = b"model-weights-data"
    manifest = {
        "weights.bin": {
            "url": "https://huggingface.co/org/repo/resolve/main/weights.bin",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "size_bytes": len(payload),
        }
    }
    assert cache.lookup(key, expected_inputs=inputs) is None

    stored = cache.store(
        key,
        inputs,
        raw_venv_tar=_sample_venv_tar(),
        raw_cache_tar=_sample_cache_tar("weights.bin", payload),
        pip_freeze=("packaging==24.2",),
        artifact_manifest=manifest,
    )
    assert stored is True

    # Files stored read-only on host
    entry_dir = cache_dir / "entries" / key
    assert (entry_dir / "meta.json").stat().st_mode & 0o222 == 0
    assert (entry_dir / "venv.tar.gz").stat().st_mode & 0o222 == 0
    assert (entry_dir / "cache.tar.gz").stat().st_mode & 0o222 == 0

    hit = cache.lookup(key, expected_inputs=inputs)
    assert hit is not None
    assert hit.pip_freeze == ("packaging==24.2",)
    assert hit.artifact_hashes == {"weights.bin": manifest["weights.bin"]["sha256"]}
    with hit.open_venv_tar() as venv_stream, hit.open_cache_tar() as cache_stream:
        assert len(venv_stream.read()) > 0
        assert cache_stream is not None
        assert len(cache_stream.read()) > 0

    # Incomplete staging entries never become visible cache hits
    stale = cache_dir / "staging" / ".tmp-incomplete"
    stale.mkdir(parents=True)
    (stale / "partial").write_bytes(b"half")
    assert cache.invalidate(key) is True
    assert cache.lookup(key, expected_inputs=inputs) is None


def test_cache_rejects_corruption_and_unsafe_tar_members(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    plan = detect_env(repo)
    cache_dir = tmp_path / "cache"
    cache = DependencyCache(cache_dir)
    key, inputs = compute_cache_key(
        repo_dir=repo,
        install_plan=plan,
        base_image="mesh/sandbox-py310:latest",
        base_image_digest="sha256:" + "a" * 64,
    )

    assert cache.store(
        key,
        inputs,
        raw_venv_tar=_sample_venv_tar(),
        raw_cache_tar=_sample_cache_tar(),
        pip_freeze=("packaging==24.2",),
        artifact_manifest={
            "weights.bin": {
                "url": "https://huggingface.co/org/repo/resolve/main/weights.bin",
                "sha256": hashlib.sha256(b"model-bytes").hexdigest(),
                "size_bytes": 11,
            }
        },
    )

    # Corrupt venv.tar.gz -> quarantined/removed and returns None
    venv_gz = cache_dir / "entries" / key / "venv.tar.gz"
    venv_gz.chmod(0o644)
    venv_gz.write_bytes(b"corrupted-gzip-bytes")
    assert cache.lookup(key, expected_inputs=inputs) is None
    assert not (cache_dir / "entries" / key).exists()

    # Unsafe tar member validation
    def _build_malicious_tar(
        arcname: str,
        *,
        tar_type: bytes = tarfile.REGTYPE,
        linkname: str = "",
        mode: int = 0o644,
    ) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            info = tarfile.TarInfo(name=arcname)
            info.type = tar_type
            info.linkname = linkname
            info.mode = mode
            if tar_type == tarfile.REGTYPE:
                data = b"evil"
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            else:
                tf.addfile(info)
        return buf.getvalue()

    for bad_tar, kind in (
        (_build_malicious_tar("../escape.txt"), "cache"),
        (_build_malicious_tar("/etc/passwd"), "cache"),
        (
            _build_malicious_tar("cache/link", tar_type=tarfile.SYMTYPE, linkname="/etc/passwd"),
            "cache",
        ),
        (
            _build_malicious_tar("venv/bin/evil", tar_type=tarfile.SYMTYPE, linkname="/etc/shadow"),
            "venv",
        ),
        (_build_malicious_tar("venv/bin/suid", mode=0o4755), "venv"),
        (_build_malicious_tar("cache/hl", tar_type=tarfile.LNKTYPE, linkname="other"), "cache"),
    ):
        with pytest.raises(CacheCorruptionError):
            normalize_and_validate_tar(bad_tar, kind=kind)  # type: ignore[arg-type]

    # Allowed standard venv python symlink succeeds
    good_venv = _build_malicious_tar(
        "venv/bin/python",
        tar_type=tarfile.SYMTYPE,
        linkname="/usr/local/bin/python",
        mode=0o777,
    )
    normalized, _ = normalize_and_validate_tar(good_venv, kind="venv", strip_prefix="venv")
    assert normalized


def test_cache_bounded_storage_lru_eviction(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    raw_venv = _sample_venv_tar()
    norm_venv, _ = normalize_and_validate_tar(raw_venv, kind="venv", strip_prefix="venv")
    single_size = len(gzip.compress(norm_venv, mtime=0))
    # Allow max 2 entries cleanly
    cache = DependencyCache(cache_dir, max_bytes=single_size * 3 + 4096, max_entries=2)

    keys = []
    for idx in range(3):
        repo = _make_repo(tmp_path, f"r{idx}", reqs=f"pkg{idx}==1.0.{idx}\n")
        plan = detect_env(repo)
        key, _inputs = compute_cache_key(
            repo_dir=repo,
            install_plan=plan,
            base_image="mesh/sandbox-py310:latest",
            base_image_digest="sha256:" + "a" * 64,
        )
        keys.append((key, _inputs, repo))

    assert cache.store(
        keys[0][0],
        keys[0][1],
        raw_venv_tar=raw_venv,
        raw_cache_tar=None,
        pip_freeze=("pkg0==1.0.0",),
        artifact_manifest={},
    )
    time.sleep(0.02)
    assert cache.store(
        keys[1][0],
        keys[1][1],
        raw_venv_tar=raw_venv,
        raw_cache_tar=None,
        pip_freeze=("pkg1==1.0.1",),
        artifact_manifest={},
    )
    time.sleep(0.02)

    # Touch keys[0] via lookup() so keys[1] becomes the least-recently-used entry
    assert cache.lookup(keys[0][0], expected_inputs=keys[0][1]) is not None
    time.sleep(0.02)

    assert cache.store(
        keys[2][0],
        keys[2][1],
        raw_venv_tar=raw_venv,
        raw_cache_tar=None,
        pip_freeze=("pkg2==1.0.2",),
        artifact_manifest={},
    )

    assert len(list((cache_dir / "entries").iterdir())) == 2
    assert cache.lookup(keys[0][0]) is not None
    assert cache.lookup(keys[1][0]) is None
    assert cache.lookup(keys[2][0]) is not None

    # Entry exceeding max_bytes is refused without corrupting existing entries
    tiny_cache = DependencyCache(tmp_path / "tiny_cache", max_bytes=64, max_entries=4)
    repo0 = tmp_path / "r0"
    k0, in0 = compute_cache_key(
        repo_dir=repo0,
        install_plan=detect_env(repo0),
        base_image="mesh/sandbox-py310:latest",
        base_image_digest="sha256:" + "a" * 64,
    )
    assert (
        tiny_cache.store(
            k0,
            in0,
            raw_venv_tar=raw_venv,
            raw_cache_tar=None,
            pip_freeze=("pkg0==1.0.0",),
            artifact_manifest={},
        )
        is False
    )


def test_cache_concurrent_store_and_lookup_is_safe(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "conc")
    plan = detect_env(repo)
    cache = DependencyCache(tmp_path / "cache")
    key, inputs = compute_cache_key(
        repo_dir=repo,
        install_plan=plan,
        base_image="mesh/sandbox-py310:latest",
        base_image_digest="sha256:" + "a" * 64,
    )
    raw_venv = _sample_venv_tar()

    def _worker(idx: int) -> bool:
        if idx % 2 == 0:
            ok = cache.store(
                key,
                inputs,
                raw_venv_tar=raw_venv,
                raw_cache_tar=None,
                pip_freeze=("packaging==24.2",),
                artifact_manifest={},
            )
            assert ok is True
        entry = cache.lookup(key, expected_inputs=inputs)
        if entry is not None:
            assert entry.pip_freeze == ("packaging==24.2",)
            return True
        return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(16)))
    assert any(results)
    final_entry = cache.lookup(key, expected_inputs=inputs)
    assert final_entry is not None
    assert final_entry.pip_freeze == ("packaging==24.2",)


def test_run_in_sandbox_cache_miss_then_hit_corruption_fallback_and_cleanup(
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path, "cached_repo")
    cache_dir = tmp_path / "host-cache"
    artifact_url = "https://huggingface.co/org/model/resolve/main/weights.bin"
    payload = b"cached-weights"
    expected_sha = hashlib.sha256(payload).hexdigest()

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b"packaging==24.2\n"
            container.files_out["/opt/venv/lib/python3.10/site-packages/packaging.py"] = b"ok=1\n"
            container.files_out["/cache/weights.bin"] = payload
            container.files_out["/cache/.manifest.json"] = json.dumps(
                {
                    "weights.bin": {
                        "url": artifact_url,
                        "sha256": expected_sha,
                        "size_bytes": len(payload),
                    }
                }
            ).encode("utf-8")
            container.log_factory = lambda _c: iter([(b"[phase_a] installed\n", None)])
        elif phase == "phase_b":
            container.log_factory = lambda _c: iter([(b"Test acc: 0.912\n", None)])

    client1 = FakeDockerClient(container_customizer=customizer)
    cfg = SandboxConfig(runs_root=tmp_path / "runs", cache_dir=cache_dir)
    res1 = run_in_sandbox(
        repo,
        ["/opt/venv/bin/python", "eval.py"],
        job_id="job-1",
        claim="c1",
        attempt=0,
        artifacts=[ArtifactSpec(url=artifact_url, sha256=expected_sha)],
        config=cfg,
        docker_client=client1,
        repo_revision="1" * 40,
        repo_source="https://github.com/org/cached_repo.git",
    )
    assert res1.cache_hit is False
    assert res1.cache_key is not None
    assert res1.pip_freeze == ("packaging==24.2",)
    assert res1.artifact_hashes == {"weights.bin": expected_sha}
    assert len(client1.created_networks) == 1
    assert all(c.removed for c in client1.created_containers)
    assert all(v.removed for v in client1.created_volumes)
    assert all(n.removed for n in client1.created_networks)

    # Run 2 in a separate job hits immutable cache without starting proxy/network/phase_a
    events: list[tuple[str, dict[str, Any]]] = []
    client2 = FakeDockerClient(container_customizer=customizer)
    res2 = run_in_sandbox(
        repo,
        ["/opt/venv/bin/python", "eval.py"],
        job_id="job-2",
        claim="c1",
        attempt=0,
        artifacts=[ArtifactSpec(url=artifact_url, sha256=expected_sha)],
        config=cfg,
        docker_client=client2,
        event_callback=lambda t, p: events.append((t, p)),
        repo_revision="1" * 40,
        repo_source="https://github.com/org/cached_repo.git",
    )
    assert res2.cache_hit is True
    assert res2.cache_key == res1.cache_key
    assert res2.phase_a_wall_time_seconds == 0.0
    assert res2.pip_freeze == ("packaging==24.2",)
    assert res2.artifact_hashes == {"weights.bin": expected_sha}
    assert "cache hit" in res2.phase_a_stdout_path.read_text(encoding="utf-8")
    assert client2.created_networks == []
    restore_c = next(
        c
        for c in client2.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "cache_restore"
    )
    assert restore_c.started is False
    assert restore_c.kwargs["network_mode"] == "none"
    assert restore_c.kwargs["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in restore_c.kwargs["security_opt"]
    assert "/opt/venv/.mesh_pip_freeze.txt" in restore_c.files_out
    assert "/cache/weights.bin" in restore_c.files_out
    # Phase B never mounts host cache_dir directly; only named ephemeral volume read-only
    phase_b_c = next(
        c
        for c in client2.created_containers
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b"
    )
    for m in phase_b_c.kwargs["mounts"]:
        assert m["Type"] == "volume"
        assert str(cache_dir) not in m["Source"]
    expected_ev = ("phase_started", {"phase": "A_install", "network": "none"})
    assert expected_ev in events
    assert ("phase_started", {"phase": "A_install", "network": "allowlist"}) not in events
    expected_log_ev = (
        "log_line",
        {
            "stream": "stdout",
            "line": f"[phase_a] cache hit {res2.cache_key}; skipped proxy install/prefetch",
        },
    )
    assert expected_log_ev in events
    assert all(c.removed for c in client2.created_containers)
    assert all(v.removed for v in client2.created_volumes)
    assert client2.removed_images == client2.committed_images == [res2.plan.phase_b_image_tag]

    # Run 3: cache_enabled=False preserves uncached path
    client3 = FakeDockerClient(container_customizer=customizer)
    res3 = run_in_sandbox(
        repo,
        ["/opt/venv/bin/python", "eval.py"],
        job_id="job-3",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs", cache_dir=cache_dir, cache_enabled=False),
        docker_client=client3,
        repo_revision="1" * 40,
        repo_source="https://github.com/org/cached_repo.git",
    )
    assert res3.cache_hit is False
    assert len(client3.created_networks) == 1

    # Run 4: transient Docker APIError during restore falls back to Phase A,
    # recreates clean cache_volume, and preserves the valid host cache entry.
    def restore_fail_customizer(container: FakeContainer) -> None:
        customizer(container)
        if container.kwargs.get("labels", {}).get("mesh.phase") == "cache_restore":

            def _boom(*_args: Any, **_kwargs: Any) -> bool:
                raise APIError("put_archive failed")

            container.put_archive = _boom  # type: ignore[method-assign]

    client4 = FakeDockerClient(container_customizer=restore_fail_customizer)
    res4 = run_in_sandbox(
        repo,
        ["/opt/venv/bin/python", "eval.py"],
        job_id="job-4",
        claim="c1",
        artifacts=[ArtifactSpec(url=artifact_url, sha256=expected_sha)],
        config=cfg,
        docker_client=client4,
        repo_revision="1" * 40,
        repo_source="https://github.com/org/cached_repo.git",
    )
    assert res4.cache_hit is False
    assert res4.exit_code == 0
    assert len(client4.created_networks) == 1
    assert all(c.removed for c in client4.created_containers)
    assert all(v.removed for v in client4.created_volumes)
    assert (cache_dir / "entries" / res1.cache_key).is_dir()

    # Run 5: CacheCorruptionError when opening/streaming archive during restore
    # invalidates the corrupted entry and falls back cleanly to Phase A.
    venv_gz = cache_dir / "entries" / res1.cache_key / "venv.tar.gz"
    meta_json = cache_dir / "entries" / res1.cache_key / "meta.json"
    orig_venv_bytes = venv_gz.read_bytes()
    orig_meta_bytes = meta_json.read_bytes()
    assert orig_venv_bytes and orig_meta_bytes
    client5 = FakeDockerClient(container_customizer=customizer)
    with pytest.MonkeyPatch.context() as mp:
        orig_open_venv = cache_mod.CacheEntry.open_venv_tar

        def _corrupt_open(self_entry: Any):
            raise CacheCorruptionError("corrupt mid-restore")

        mp.setattr(cache_mod.CacheEntry, "open_venv_tar", _corrupt_open)
        res5 = run_in_sandbox(
            repo,
            ["/opt/venv/bin/python", "eval.py"],
            job_id="job-5",
            claim="c1",
            artifacts=[ArtifactSpec(url=artifact_url, sha256=expected_sha)],
            config=cfg,
            docker_client=client5,
            repo_revision="1" * 40,
            repo_source="https://github.com/org/cached_repo.git",
        )
        assert res5.cache_hit is False
        assert res5.exit_code == 0
        assert orig_open_venv is not None
    assert (cache_dir / "entries" / res1.cache_key).is_dir()  # repopulated by fallback Phase A


def test_invalid_cache_limits_raise_config_validation_error(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "bad_cfg")
    with pytest.raises(ConfigValidationError, match="cache_max_bytes"):
        build_sandbox_plan(
            repo,
            ["python", "eval.py"],
            job_id="j1",
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / "runs", cache_max_bytes=0),
        )
    with pytest.raises(ConfigValidationError, match="cache_max_entries"):
        build_sandbox_plan(
            repo,
            ["python", "eval.py"],
            job_id="j1",
            claim="c1",
            config=SandboxConfig(runs_root=tmp_path / "runs", cache_max_entries=-1),
        )


def test_cache_concurrent_store_clear_prune_and_lock_gc(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "race_repo")
    plan = detect_env(repo)
    cache_dir = tmp_path / "race_cache"
    cache = DependencyCache(cache_dir, max_entries=4)
    key, inputs = compute_cache_key(
        repo_dir=repo,
        install_plan=plan,
        base_image="mesh/sandbox-py310:latest",
        base_image_digest="sha256:" + "a" * 64,
    )
    raw_venv = _sample_venv_tar()

    def _writer_or_clear(idx: int) -> None:
        if idx % 3 == 0:
            cache.clear()
        elif idx % 3 == 1:
            cache.invalidate(key)
        else:
            cache.store(
                key,
                inputs,
                raw_venv_tar=raw_venv,
                raw_cache_tar=None,
                pip_freeze=("packaging==24.2",),
                artifact_manifest={},
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(_writer_or_clear, i) for i in range(24)]
        for fut in futures:
            fut.result()

    # WeakValueDictionary reclaims unused lock entries once no longer referenced
    cache.clear()
    gc.collect()
    stale_locks = [p for p in list(cache_mod._PROCESS_LOCKS.keys()) if cache.locks_dir in p.parents]
    assert stale_locks == []


def test_allowlist_hosts_must_match_between_sandbox_and_claim_runner(tmp_path: Path) -> None:
    claims_file = ClaimsFile.model_validate_json(FIXTURES_CLAIMS_PATH.read_text(encoding="utf-8"))
    claim = claims_file.claims[0].model_copy(
        update={
            "entry": claims_file.claims[0].entry.model_copy(
                update={"deterministic": True, "argv": ["/opt/venv/bin/python", "eval.py"]}
            ),
            "needs": claims_file.claims[0].needs.model_copy(update={"artifacts": []}),
        }
    )
    src_repo = _make_repo(tmp_path, "allowlist_repo")
    cache_dir = tmp_path / "allowlist-cache"
    allowlist = ["pypi.org", "files.pythonhosted.org", "huggingface.co", "github.com"]

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b"packaging==24.2\n"
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.log_factory = lambda _c: iter([(b"Test acc: 91.2\n", None)])

    def _checkout(source: str | Path, commit_sha: str, dest_dir: str | Path) -> CheckoutResult:
        dest = Path(dest_dir)
        for item in src_repo.iterdir():
            (dest / item.name).write_bytes(item.read_bytes())
        return CheckoutResult(
            repo_dir=dest,
            commit_sha=commit_sha,
            source=str(source),
            size_bytes=64,
            submodules_enabled=False,
        )

    assert claims_file.repo is not None
    client1 = FakeDockerClient(container_customizer=customizer)
    warm_res = run_in_sandbox(
        src_repo,
        ["/opt/venv/bin/python", "eval.py"],
        job_id="warm-job",
        claim="c1",
        config=SandboxConfig(
            runs_root=tmp_path / "runs",
            cache_dir=cache_dir,
            allowlist_hosts=tuple(allowlist),
        ),
        docker_client=client1,
        repo_revision=claims_file.repo.commit,
        repo_source=claims_file.repo.url,
    )
    assert warm_res.cache_hit is False

    # Matching allowlist hits cache; narrower allowlist misses cache
    client2 = FakeDockerClient(container_customizer=customizer)
    hits: list[bool] = []

    def _wrapped(*args: Any, **kwargs: Any):
        r = run_in_sandbox(*args, docker_client=client2, **kwargs)
        hits.append(r.cache_hit)
        return r

    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="hit-job",
        runs_root=tmp_path / "runs",
        checkout_fn=_checkout,
        sandbox_fn=_wrapped,
    )
    v_hit = runner.run(
        claim,
        RunConfig(
            timeout_s=60,
            n_runs=1,
            cache_dir=str(cache_dir),
            max_cpus=1.0,
            max_mem_mb=512,
            pids_limit=64,
            allowlist_hosts=allowlist,
            offline_phase_b=True,
        ),
    )
    assert v_hit.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert hits == [True]

    hits.clear()
    v_miss = runner.run(
        claim,
        RunConfig(
            timeout_s=60,
            n_runs=1,
            cache_dir=str(cache_dir),
            max_cpus=1.0,
            max_mem_mb=512,
            pids_limit=64,
            allowlist_hosts=["pypi.org"],
            offline_phase_b=True,
        ),
    )
    assert v_miss.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert hits == [False]


def test_claim_runner_multi_run_reuses_cache_across_attempts(tmp_path: Path) -> None:
    claims_file = ClaimsFile.model_validate_json(FIXTURES_CLAIMS_PATH.read_text(encoding="utf-8"))
    nondet_claim = claims_file.claims[0].model_copy(
        update={
            "entry": claims_file.claims[0].entry.model_copy(
                update={"deterministic": False, "argv": ["/opt/venv/bin/python", "eval.py"]}
            ),
            "needs": claims_file.claims[0].needs.model_copy(update={"artifacts": []}),
        }
    )
    src_repo = _make_repo(tmp_path, "src_repo")
    cache_dir = tmp_path / "runner-cache"

    def _checkout(source: str | Path, commit_sha: str, dest_dir: str | Path) -> CheckoutResult:
        dest = Path(dest_dir)
        for item in src_repo.iterdir():
            (dest / item.name).write_bytes(item.read_bytes())
        return CheckoutResult(
            repo_dir=dest,
            commit_sha=commit_sha,
            source=str(source),
            size_bytes=64,
            submodules_enabled=False,
        )

    def customizer(container: FakeContainer) -> None:
        phase = container.kwargs.get("labels", {}).get("mesh.phase")
        if phase == "phase_a":
            container.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b"packaging==24.2\n"
            container.files_out["/cache/.manifest.json"] = b"{}"
        elif phase == "phase_b":
            container.log_factory = lambda _c: iter([(b"Test acc: 91.2\n", None)])

    client = FakeDockerClient(container_customizer=customizer)
    seen_hits: list[bool] = []

    def _wrapped_sandbox(*args: Any, **kwargs: Any):
        res = run_in_sandbox(*args, docker_client=client, **kwargs)
        seen_hits.append(res.cache_hit)
        return res

    runner = SandboxClaimRunner(
        repo=claims_file.repo,
        job_id="job-multi-cache",
        runs_root=tmp_path / "runs",
        checkout_fn=_checkout,
        sandbox_fn=_wrapped_sandbox,
    )
    verdict = runner.run(
        nondet_claim,
        RunConfig(
            timeout_s=60,
            n_runs=3,
            cache_dir=str(cache_dir),
            max_cpus=1.0,
            max_mem_mb=512,
            pids_limit=64,
            allowlist_hosts=["pypi.org"],
            offline_phase_b=True,
        ),
    )
    assert verdict.verdict == VerdictKind.MATCH_WITHIN_TOLERANCE
    assert seen_hits == [False, True, True]
    assert len(client.created_networks) == 1
    assert all(c.removed for c in client.created_containers)
    assert all(v.removed for v in client.created_volumes)


def test_cache_clear_cleans_orphaned_staging_without_entries_and_keeps_active_writer(
    tmp_path: Path,
) -> None:
    import threading

    cache_dir = tmp_path / "orphan_cache"
    cache = DependencyCache(cache_dir)

    orphan = cache.staging_dir / ".tmp-orphan-crashed"
    orphan.mkdir(parents=True)
    (orphan / "venv.tar.gz").write_bytes(b"partial")
    orphan_lock = cache._staging_lock_path(orphan.name)
    orphan_lock.parent.mkdir(parents=True, exist_ok=True)
    orphan_lock.write_bytes(b"")

    active = cache.staging_dir / ".tmp-active-writer"
    active.mkdir(parents=True)
    (active / "partial.bin").write_bytes(b"in-progress")
    active_lock = cache._staging_lock_path(active.name)

    assert not cache.entries_dir.exists()

    lock_acquired = threading.Event()
    release_lock = threading.Event()

    def _hold_active_staging() -> None:
        with cache_mod._advisory_lock(active_lock):
            lock_acquired.set()
            assert release_lock.wait(timeout=5.0)

    holder = threading.Thread(target=_hold_active_staging, daemon=True)
    holder.start()
    try:
        assert lock_acquired.wait(timeout=5.0)
        removed = cache.clear()
        assert removed == 0
        assert not orphan.exists()
        assert not orphan_lock.exists()
        assert active.exists()
        assert (active / "partial.bin").read_bytes() == b"in-progress"
    finally:
        release_lock.set()
        holder.join(timeout=5.0)

    # Once active writer releases lock without promoting, a subsequent clear() cleans it
    assert cache.clear() == 0
    assert not active.exists()
    assert not active_lock.exists()


def _assert_contract_event_payload_compatible(event_type: str, payload: dict[str, Any]) -> None:
    """Validate emitted event payloads against upstream EVENT_PAYLOAD_MODELS or exact schema."""
    import importlib

    try:
        events_mod = importlib.import_module("mesh.contracts.events")
    except ModuleNotFoundError:
        events_mod = None

    if events_mod is not None:
        model = events_mod.EVENT_PAYLOAD_MODELS[event_type]
        model.model_validate(payload)

    if event_type == "phase_started":
        assert set(payload.keys()) == {"phase", "network"}
        assert payload["phase"] in {"A_install", "B_run"}
        assert payload["network"] in {"allowlist", "none"}
    elif event_type == "log_line":
        assert set(payload.keys()) == {"stream", "line"}
        assert payload["stream"] in {"stdout", "stderr"}
        assert isinstance(payload["line"], str)
    elif event_type == "claim_started":
        assert set(payload.keys()) == {"argv"}
        assert isinstance(payload["argv"], list)


def test_cache_hit_events_comply_with_upstream_contracts(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    cache_dir = tmp_path / "cache"

    def customizer(c: FakeContainer) -> None:
        if c.kwargs.get("labels", {}).get("mesh.phase") == "phase_a":
            c.files_out["/opt/venv"] = _sample_venv_tar()
            c.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b"packaging==24.2\n"
            c.files_out["/cache"] = _sample_cache_tar()
            c.files_out["/cache/.manifest.json"] = b"{}"
        elif c.kwargs.get("labels", {}).get("mesh.phase") == "cache_restore":
            c.files_out["/opt/venv/.mesh_pip_freeze.txt"] = b"packaging==24.2\n"
            c.files_out["/cache/.manifest.json"] = b"{}"
        elif c.kwargs.get("labels", {}).get("mesh.phase") == "phase_b":
            c.logs_chunks = [(b"Test acc: 0.912\n", None)]

    # Cold run populates cache
    client1 = FakeDockerClient(container_customizer=customizer)
    events1: list[tuple[str, dict[str, Any]]] = []
    res1 = run_in_sandbox(
        repo,
        ["/opt/venv/bin/python", "eval.py"],
        job_id="job-ev-cold",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs", cache_dir=cache_dir),
        docker_client=client1,
        event_callback=lambda et, pl: events1.append((et, dict(pl))),
        repo_revision="2" * 40,
        repo_source="https://github.com/org/cached_repo.git",
    )
    assert res1.cache_hit is False
    for et, pl in events1:
        _assert_contract_event_payload_compatible(et, pl)

    # Warm run uses cache: no allowlist activity, strict PhaseStartedPayload + LogLinePayload
    client2 = FakeDockerClient(container_customizer=customizer)
    events2: list[tuple[str, dict[str, Any]]] = []
    res2 = run_in_sandbox(
        repo,
        ["/opt/venv/bin/python", "eval.py"],
        job_id="job-ev-warm",
        claim="c1",
        config=SandboxConfig(runs_root=tmp_path / "runs", cache_dir=cache_dir),
        docker_client=client2,
        event_callback=lambda et, pl: events2.append((et, dict(pl))),
        repo_revision="2" * 40,
        repo_source="https://github.com/org/cached_repo.git",
    )
    assert res2.cache_hit is True
    assert res2.cache_key is not None
    assert ("phase_started", {"phase": "A_install", "network": "none"}) in events2
    assert ("phase_started", {"phase": "A_install", "network": "allowlist"}) not in events2
    assert any(
        et == "log_line"
        and pl["stream"] == "stdout"
        and f"cache hit {res2.cache_key}" in pl["line"]
        for et, pl in events2
    )
    for et, pl in events2:
        _assert_contract_event_payload_compatible(et, pl)
