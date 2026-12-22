# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Offline tests for safe git checkout."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from mesh.runner.checkout import (
    CheckoutTimeoutError,
    InvalidRepoUrlError,
    RepoNotFoundError,
    RepoTooLargeError,
    ShaMismatchError,
    checkout_repo,
    force_rmtree,
)


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=repo,
        env=merged_env,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "--quiet")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-qm", "initial commit")
    return _git(repo, "rev-parse", "HEAD")


def test_checkout_pinned_head_and_historical_sha(tmp_path: Path) -> None:
    src = tmp_path / "src_repo"
    sha1 = _init_repo(src)
    (src / "step2.txt").write_text("second\n", encoding="utf-8")
    _git(src, "add", "step2.txt")
    _git(src, "commit", "-qm", "second commit")
    sha2 = _git(src, "rev-parse", "HEAD")

    dst_hist = tmp_path / "dst_hist"
    res1 = checkout_repo(src, sha1, dst_hist)
    assert res1.commit_sha == sha1
    assert res1.repo_dir == dst_hist.resolve()
    assert res1.submodules_enabled is False
    assert (dst_hist / "README.md").is_file()
    assert not (dst_hist / "step2.txt").exists()
    assert _git(dst_hist, "rev-parse", "HEAD") == sha1
    assert _git(dst_hist, "rev-list", "--count", "HEAD") == "1"

    dst_head = tmp_path / "dst_head"
    res2 = checkout_repo(src, sha2, dst_head)
    assert res2.commit_sha == sha2
    assert (dst_head / "step2.txt").read_text(encoding="utf-8") == "second\n"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://github.com/owner/repo",
        "ssh://github.com/owner/repo.git",
        "git://github.com/owner/repo.git",
        "git@github.com:owner/repo.git",
        "file:///tmp/some-repo",
        "https://gitlab.com/owner/repo",
        "https://raw.githubusercontent.com/owner/repo",
        "https://user:secret@github.com/owner/repo",
        "https://github.com:8443/owner/repo",
        "https://github.com/owner/repo?foo=bar",
        "https://github.com/owner/repo#frag",
        "https://github.com/owner/repo/tree/main",
        "https://github.com/only-owner",
        "",
        "   ",
        "-uext::sh",
    ],
)
def test_rejects_disallowed_remote_urls(tmp_path: Path, bad_url: str) -> None:
    fake_sha = "a" * 40
    with pytest.raises(InvalidRepoUrlError):
        checkout_repo(bad_url, fake_sha, tmp_path / "out")


@pytest.mark.parametrize(
    "bad_sha",
    [
        "",
        "HEAD",
        "main",
        "a" * 39,
        "a" * 41,
        "g" * 40,
        "-" + "a" * 39,
    ],
)
def test_rejects_invalid_commit_sha(tmp_path: Path, bad_sha: str) -> None:
    src = tmp_path / "src"
    _init_repo(src)
    with pytest.raises(InvalidRepoUrlError):
        checkout_repo(src, bad_sha, tmp_path / "out")


def test_local_path_disallowed_when_allow_local_false(tmp_path: Path) -> None:
    src = tmp_path / "src"
    sha = _init_repo(src)
    with pytest.raises(InvalidRepoUrlError):
        checkout_repo(src, sha, tmp_path / "out", allow_local=False)


def test_repo_not_found_and_missing_sha(tmp_path: Path) -> None:
    with pytest.raises(RepoNotFoundError):
        checkout_repo(tmp_path / "does_not_exist", "a" * 40, tmp_path / "out1")

    not_git = tmp_path / "not_git"
    not_git.mkdir()
    with pytest.raises(RepoNotFoundError):
        checkout_repo(not_git, "a" * 40, tmp_path / "out2")

    src = tmp_path / "src"
    _init_repo(src)
    missing_sha = "0" * 40
    dst = tmp_path / "out3"
    with pytest.raises(RepoNotFoundError):
        checkout_repo(src, missing_sha, dst)
    assert not dst.exists()


def test_sha_mismatch_raises_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = tmp_path / "src"
    sha = _init_repo(src)
    dst = tmp_path / "dst"

    real_run = subprocess.run

    def fake_run(
        cmd: list[str], *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        if "rev-parse" in cmd and "HEAD^{commit}" in cmd:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout=("f" * 40) + "\n",
                stderr="",
            )
        return real_run(cmd, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(ShaMismatchError):
        checkout_repo(src, sha, dst)
    assert not dst.exists()


def test_oversized_repo_raises_too_large(tmp_path: Path) -> None:
    src = tmp_path / "big_src"
    src.mkdir()
    _git(src, "init", "--quiet")
    _git(src, "config", "user.email", "test@example.com")
    _git(src, "config", "user.name", "Test User")
    # Compressible payload (200 KiB) exceeds 50 KiB limit even if .git pack is tiny.
    (src / "big.bin").write_bytes(b"\x00" * (200 * 1024))
    _git(src, "add", "big.bin")
    _git(src, "commit", "-qm", "big file")
    sha = _git(src, "rev-parse", "HEAD")

    dst = tmp_path / "big_dst"
    with pytest.raises(RepoTooLargeError):
        checkout_repo(src, sha, dst, max_size_bytes=50 * 1024)
    assert not dst.exists()


def test_timeout_raises_checkout_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = tmp_path / "src"
    sha = _init_repo(src)
    dst = tmp_path / "dst"

    real_run = subprocess.run

    def slow_run(
        cmd: list[str], *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        if "fetch" in cmd:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=0.01)
        return real_run(cmd, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(subprocess, "run", slow_run)

    with pytest.raises(CheckoutTimeoutError):
        checkout_repo(src, sha, dst, timeout_seconds=1.0)
    assert not dst.exists()


def test_malicious_post_checkout_hook_not_executed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = tmp_path / "src"
    sha = _init_repo(src)

    marker = tmp_path / "hook_marker.txt"
    template_dir = tmp_path / "template"
    hooks_dir = template_dir / "hooks"
    hooks_dir.mkdir(parents=True)
    hook_script = hooks_dir / "post-checkout"
    hook_script.write_text(
        f"#!/bin/sh\ntouch {marker}\n",
        encoding="utf-8",
    )
    hook_script.chmod(hook_script.stat().st_mode | stat.S_IXUSR)

    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    (fake_home / ".gitconfig").write_text(
        f"[core]\n\thooksPath = {hooks_dir}\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(template_dir))
    monkeypatch.setenv("HOME", str(fake_home))

    dst = tmp_path / "dst"
    res = checkout_repo(src, sha, dst)
    assert res.commit_sha == sha
    assert not marker.exists()


def test_lfs_smudge_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "lfs_src"
    src.mkdir()
    _git(src, "init", "--quiet")
    _git(src, "config", "user.email", "test@example.com")
    _git(src, "config", "user.name", "Test User")
    (src / ".gitattributes").write_text(
        "*.bin filter=lfs diff=lfs merge=lfs -text\n",
        encoding="utf-8",
    )
    pointer_text = (
        "version https://git-lfs.github.com/spec/v1\noid sha256:" + ("0" * 64) + "\nsize 1234\n"
    )
    (src / "weights.bin").write_text(pointer_text, encoding="utf-8")
    _git(src, "add", ".gitattributes", "weights.bin")
    _git(src, "commit", "-qm", "lfs pointer")
    sha = _git(src, "rev-parse", "HEAD")

    marker = tmp_path / "lfs_smudge_ran.txt"
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    (fake_home / ".gitconfig").write_text(
        f'[filter "lfs"]\n\tsmudge = sh -c "touch {marker} && exit 1"\n\trequired = true\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(fake_home))

    dst = tmp_path / "lfs_dst"
    res = checkout_repo(src, sha, dst)
    assert res.commit_sha == sha
    assert not marker.exists()
    assert (dst / "weights.bin").read_text(encoding="utf-8") == pointer_text


def test_submodules_disabled_by_default_and_opt_in(tmp_path: Path) -> None:
    sub = tmp_path / "sub_repo"
    _init_repo(sub)
    (sub / "subfile.txt").write_text("from submodule\n", encoding="utf-8")
    _git(sub, "add", "subfile.txt")
    _git(sub, "commit", "-qm", "add subfile")

    parent = tmp_path / "parent_repo"
    _init_repo(parent)
    _git(
        parent,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        str(sub),
        "vendor/sub",
    )
    _git(parent, "commit", "-qm", "add submodule")
    parent_sha = _git(parent, "rev-parse", "HEAD")

    dst_default = tmp_path / "dst_default"
    res_default = checkout_repo(parent, parent_sha, dst_default)
    assert res_default.submodules_enabled is False
    assert not (dst_default / "vendor" / "sub" / "subfile.txt").exists()

    dst_opt_in = tmp_path / "dst_opt_in"
    res_opt_in = checkout_repo(parent, parent_sha, dst_opt_in, allow_submodules=True)
    assert res_opt_in.submodules_enabled is True
    subfile = dst_opt_in / "vendor" / "sub" / "subfile.txt"
    assert subfile.read_text(encoding="utf-8") == "from submodule\n"


def test_force_rmtree_and_checkout_cleanup_handle_readonly_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify cleanup clears read-only bits on .git files (needed on Windows)."""
    import shutil

    ro_root = tmp_path / "ro_tree"
    pack_dir = ro_root / ".git" / "objects" / "pack"
    pack_dir.mkdir(parents=True)
    pack_file = pack_dir / "pack-test.idx"
    pack_file.write_bytes(b"idx")
    pack_file.chmod(stat.S_IREAD)

    real_rmtree = shutil.rmtree
    chmod_seen: list[str] = []
    real_chmod = os.chmod

    def tracking_chmod(p: str | bytes | int, mode: int, *args: object, **kwargs: object) -> None:
        chmod_seen.append(str(p))
        real_chmod(p, mode, *args, **kwargs)  # type: ignore[arg-type]

    def simulated_win_rmtree(path: Path, **kwargs: object) -> None:
        # Simulate Windows raising PermissionError on read-only file unlink until chmod runs.
        handler = kwargs.get("onexc") or kwargs.get("onerror")
        if (
            handler is not None
            and pack_file.exists()
            and (pack_file.stat().st_mode & stat.S_IWRITE) == 0
        ):
            err = PermissionError("read-only")
            if "onexc" in kwargs:
                kwargs["onexc"](lambda p: Path(p).unlink(), str(pack_file), err)  # type: ignore[operator]
            else:
                kwargs["onerror"](
                    lambda p: Path(p).unlink(), str(pack_file), (PermissionError, err, None)
                )  # type: ignore[operator]
        return real_rmtree(path)

    monkeypatch.setattr(os, "chmod", tracking_chmod)
    monkeypatch.setattr(shutil, "rmtree", simulated_win_rmtree)

    force_rmtree(ro_root)
    assert not ro_root.exists()
    assert str(pack_file) in chmod_seen
