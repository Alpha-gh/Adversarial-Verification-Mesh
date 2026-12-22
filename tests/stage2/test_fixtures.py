# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Tests verifying Stage 2 fixture repos with checkout and envdetect."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from mesh.runner.checkout import checkout_repo
from mesh.runner.envdetect import detect_env

FIXTURES_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "repos"


def _make_git_repo_from_fixture(fixture_name: str, tmp_path: Path) -> tuple[Path, str]:
    repo_dir = tmp_path / fixture_name
    shutil.copytree(FIXTURES_ROOT / fixture_name, repo_dir)
    subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "init", "--quiet"],
        cwd=repo_dir,
        check=True,
    )
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "fixture"],
        cwd=repo_dir,
        check=True,
    )
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return repo_dir, sha


def test_toy_honest_checkout_and_envdetect(tmp_path: Path) -> None:
    src, sha = _make_git_repo_from_fixture("toy_honest", tmp_path / "src")
    dst = tmp_path / "dst" / "toy_honest"
    res = checkout_repo(src, sha, dst)
    assert res.commit_sha == sha
    assert (dst / "eval.py").is_file()

    plan = detect_env(dst)
    assert plan.strategy == "requirements"
    assert plan.primary_file == "requirements.txt"
    assert plan.python_version == "3.10"
    assert plan.unsupported_python is False


def test_toy_pyproject_checkout_and_envdetect(tmp_path: Path) -> None:
    src, sha = _make_git_repo_from_fixture("toy_pyproject", tmp_path / "src")
    dst = tmp_path / "dst" / "toy_pyproject"
    res = checkout_repo(src, sha, dst)
    assert res.commit_sha == sha

    plan = detect_env(dst)
    assert plan.strategy == "pyproject"
    assert plan.primary_file == "pyproject.toml"
    assert plan.python_version == "3.10"
    assert plan.unsupported_python is False


def test_toy_noreqs_checkout_and_envdetect(tmp_path: Path) -> None:
    src, sha = _make_git_repo_from_fixture("toy_noreqs", tmp_path / "src")
    dst = tmp_path / "dst" / "toy_noreqs"
    res = checkout_repo(src, sha, dst)
    assert res.commit_sha == sha

    plan = detect_env(dst)
    assert plan.strategy == "none"
    assert plan.primary_file is None
    assert plan.detected_files == ()
    assert plan.python_version == "3.10"
    assert plan.unsupported_python is False


def test_toy_phase_a_proxy_checkout_and_envdetect(tmp_path: Path) -> None:
    src, sha = _make_git_repo_from_fixture("toy_phase_a_proxy", tmp_path / "src")
    dst = tmp_path / "dst" / "toy_phase_a_proxy"
    res = checkout_repo(src, sha, dst)
    assert res.commit_sha == sha
    eval_src = (dst / "eval.py").read_text(encoding="utf-8")
    assert "/.dockerenv" in eval_src
    assert "/run/.containerenv" in eval_src

    plan = detect_env(dst)
    assert plan.strategy == "requirements"
    assert plan.primary_file == "requirements.txt"
    assert plan.dependencies == ("typing-extensions==4.12.2",)
    assert plan.python_version == "3.10"
    assert plan.unsupported_python is False
