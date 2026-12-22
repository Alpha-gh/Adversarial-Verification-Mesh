# Stage 2 · Sandbox runner · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Static environment detection from checked-out repository files.

Never imports or executes any code from the target repository.
"""

from __future__ import annotations

import ast
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

SUPPORTED_PYTHON_VERSIONS: tuple[str, ...] = ("3.10", "3.11", "3.12")
DEFAULT_PYTHON_VERSION = "3.10"

InstallStrategy = Literal["requirements", "pyproject", "setup_py", "conda", "none"]

_CONDA_PYTHON_RE = re.compile(r"^python\s*([<>=!~].*)$")
_SPEC_CLAUSE_RE = re.compile(r"^(===|==|~=|!=|>=|<=|>|<|\^|~)\s*(.+)$")
_VERSION_RE = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+|\*))?(?:\.\*)?$")


@dataclass(frozen=True)
class InstallPlan:
    """Static install plan derived from repository dependency manifests."""

    strategy: InstallStrategy
    detected_files: tuple[str, ...]
    primary_file: str | None
    python_version: str | None
    base_image: str | None
    python_requires: str | None
    unsupported_python: bool
    dependencies: tuple[str, ...]
    install_commands: tuple[tuple[str, ...], ...]
    ignored_dockerfile: bool = False
    warnings: tuple[str, ...] = ()


def _parse_version_tuple(raw: str) -> tuple[tuple[int, ...], bool] | None:
    """Return ((major, minor, ...), is_wildcard) or None if unparseable."""
    cleaned = raw.strip()
    wildcard = cleaned.endswith(".*")
    if wildcard:
        cleaned = cleaned[:-2]
    if not cleaned:
        return None
    parts = cleaned.split(".")
    nums: list[int] = []
    for part in parts:
        if part == "*":
            wildcard = True
            break
        if not part.isdigit():
            return None
        nums.append(int(part))
    if not nums:
        return None
    return tuple(nums), wildcard


def _pad_ver(ver: tuple[int, ...], length: int = 3) -> tuple[int, ...]:
    if len(ver) >= length:
        return ver[:length]
    return ver + (0,) * (length - len(ver))


def _matches_clause(candidate: tuple[int, int], clause: str) -> bool:
    clause = clause.strip()
    if not clause:
        return True

    match = _SPEC_CLAUSE_RE.fullmatch(clause)
    if not match:
        # Bare version (e.g. conda "3.10" or "3.10.*")
        parsed = _parse_version_tuple(clause)
        if parsed is None:
            return True
        ver, wildcard = parsed
        if len(ver) == 1:
            return candidate[0] == ver[0]
        if wildcard or len(ver) == 2:
            return candidate == (ver[0], ver[1])
        return candidate == (ver[0], ver[1])

    op, raw_ver = match.group(1), match.group(2).strip()
    parsed = _parse_version_tuple(raw_ver)
    if parsed is None:
        return True
    ver, wildcard = parsed

    cand3 = (candidate[0], candidate[1], 999)
    cand3_low = (candidate[0], candidate[1], 0)
    ver3 = _pad_ver(ver, 3)

    if op in {"==", "==="}:
        if len(ver) == 1:
            return candidate[0] == ver[0] if wildcard else False
        return candidate == (ver[0], ver[1])

    if op == "!=":
        if len(ver) == 1:
            return candidate[0] != ver[0] if wildcard else True
        return candidate != (ver[0], ver[1])

    if op == ">=":
        if len(ver) <= 2:
            return candidate >= _pad_ver(ver, 2)
        return cand3 >= ver3

    if op == ">":
        if len(ver) <= 2:
            return candidate > _pad_ver(ver, 2)
        return candidate >= (ver[0], ver[1])

    if op == "<=":
        if len(ver) <= 2:
            return candidate <= _pad_ver(ver, 2)
        return cand3_low <= ver3

    if op == "<":
        if len(ver) <= 2:
            return candidate < _pad_ver(ver, 2)
        return cand3_low < ver3

    if op == "~=":
        if len(ver) <= 2:
            return candidate[0] == ver[0] and candidate >= _pad_ver(ver, 2)
        return candidate == (ver[0], ver[1])

    if op == "^":
        if ver[0] > 0:
            upper = (ver[0] + 1, 0)
        elif len(ver) >= 2:
            upper = (0, ver[1] + 1)
        else:
            upper = (1, 0)
        return _pad_ver(ver, 2) <= candidate < upper

    if op == "~":
        if len(ver) == 1:
            return candidate[0] == ver[0]
        return candidate[0] == ver[0] and candidate[1] == ver[1]

    return True


def _matches_specifier(candidate_str: str, spec_expr: str) -> bool:
    major_s, minor_s = candidate_str.split(".")
    candidate = (int(major_s), int(minor_s))
    # Support Poetry "||" union expressions if encountered
    or_groups = [grp.strip() for grp in spec_expr.split("||") if grp.strip()]
    if not or_groups:
        return True
    for group in or_groups:
        clauses = [c.strip() for c in group.split(",") if c.strip()]
        if all(_matches_clause(candidate, clause) for clause in clauses):
            return True
    return False


def _select_python_version(
    specifiers: list[str],
) -> tuple[str | None, str | None, bool]:
    """Select one of SUPPORTED_PYTHON_VERSIONS or flag unsupported_python."""
    cleaned = [s.strip() for s in specifiers if s and s.strip()]
    if not cleaned:
        return DEFAULT_PYTHON_VERSION, None, False

    combined_text = "; ".join(cleaned)
    for candidate in SUPPORTED_PYTHON_VERSIONS:
        if all(_matches_specifier(candidate, spec) for spec in cleaned):
            return candidate, combined_text, False

    return None, combined_text, True


def _parse_requirements_txt(path: Path) -> tuple[str, ...]:
    deps: list[str] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if " #" in line:
            line = line.split(" #", 1)[0].strip()
        if line:
            deps.append(line)
    return tuple(deps)


def _parse_pyproject_toml(
    path: Path,
) -> tuple[tuple[str, ...], str | None, list[str]]:
    warnings: list[str] = []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
    except tomllib.TOMLDecodeError as exc:
        warnings.append(f"Failed to parse pyproject.toml: {exc}")
        return (), None, warnings

    deps: list[str] = []
    py_req: str | None = None

    project = data.get("project")
    if isinstance(project, dict):
        raw_req = project.get("requires-python")
        if isinstance(raw_req, str) and raw_req.strip():
            py_req = raw_req.strip()
        raw_deps = project.get("dependencies")
        if isinstance(raw_deps, list):
            deps.extend(
                str(item).strip() for item in raw_deps if isinstance(item, str) and item.strip()
            )

    tool = data.get("tool")
    if isinstance(tool, dict):
        poetry = tool.get("poetry")
        if isinstance(poetry, dict):
            p_deps = poetry.get("dependencies")
            if isinstance(p_deps, dict):
                for name, spec in p_deps.items():
                    if not isinstance(name, str):
                        continue
                    if name.lower() == "python":
                        if py_req is None and isinstance(spec, str) and spec.strip():
                            py_req = spec.strip()
                    elif isinstance(spec, str):
                        deps.append(f"{name} ({spec})" if spec.strip() else name)
                    else:
                        deps.append(name)

    return tuple(deps), py_req, warnings


def _literal_from_ast(
    node: ast.AST,
    bindings: dict[str, object],
) -> object | None:
    if isinstance(node, ast.Name) and node.id in bindings:
        return bindings[node.id]
    try:
        value: object = ast.literal_eval(node)
        return value
    except (ValueError, TypeError):
        return None


def _is_setup_call(node: ast.Call) -> bool:
    if isinstance(node.func, ast.Name):
        return node.func.id == "setup"
    if isinstance(node.func, ast.Attribute):
        return node.func.attr == "setup"
    return False


def _parse_setup_py(path: Path) -> tuple[tuple[str, ...], str | None, list[str]]:
    """Inspect setup.py via static AST parsing only (never executed or imported)."""
    warnings: list[str] = []
    try:
        tree = ast.parse(
            path.read_text(encoding="utf-8", errors="replace"),
            filename=str(path),
        )
    except SyntaxError as exc:
        warnings.append(f"Failed to parse setup.py AST: {exc}")
        return (), None, warnings

    bindings: dict[str, object] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
            if isinstance(target, ast.Name):
                val = _literal_from_ast(stmt.value, bindings)
                if val is not None:
                    bindings[target.id] = val

    deps: list[str] = []
    py_req: str | None = None

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not _is_setup_call(node):
            continue
        for kw in node.keywords:
            if kw.arg == "python_requires":
                val = _literal_from_ast(kw.value, bindings)
                if isinstance(val, str) and val.strip():
                    py_req = val.strip()
            elif kw.arg == "install_requires":
                val = _literal_from_ast(kw.value, bindings)
                if isinstance(val, (list, tuple)):
                    deps.extend(
                        item.strip()
                        for item in val
                        if isinstance(item, str) and item.strip()
                    )
                elif isinstance(val, str) and val.strip():
                    deps.extend(
                        line.strip()
                        for line in val.splitlines()
                        if line.strip() and not line.strip().startswith("#")
                    )

    return tuple(deps), py_req, warnings


def _parse_conda_python_spec(entry: str) -> tuple[str | None, str | None]:
    """Return (spec_for_matcher, original_text) if entry constrains python."""
    cleaned = entry.strip()
    match = _CONDA_PYTHON_RE.fullmatch(cleaned)
    if not match:
        return None, None
    raw_spec = match.group(1).strip()
    clauses = []
    for clause in raw_spec.split(","):
        c = clause.strip()
        if c.startswith("=") and not c.startswith("=="):
            c = f"=={c[1:].strip()}"
        if c:
            clauses.append(c)
    if not clauses:
        return None, None
    return ",".join(clauses), cleaned


def _parse_environment_yml(
    path: Path,
) -> tuple[tuple[str, ...], str | None, str | None, list[str]]:
    warnings: list[str] = []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace"))
    except yaml.YAMLError as exc:
        warnings.append(f"Failed to parse {path.name}: {exc}")
        return (), None, None, warnings

    if not isinstance(data, dict):
        return (), None, None, warnings

    deps: list[str] = []
    py_spec_matcher: str | None = None
    py_spec_original: str | None = None

    raw_deps = data.get("dependencies")
    if isinstance(raw_deps, list):
        for item in raw_deps:
            if isinstance(item, str) and item.strip():
                entry = item.strip()
                matcher_spec, orig_text = _parse_conda_python_spec(entry)
                if matcher_spec is not None:
                    py_spec_matcher = matcher_spec
                    py_spec_original = orig_text
                else:
                    deps.append(entry)
            elif isinstance(item, dict):
                pip_deps = item.get("pip")
                if isinstance(pip_deps, list):
                    for pip_item in pip_deps:
                        if isinstance(pip_item, str) and pip_item.strip():
                            deps.append(pip_item.strip())

    return tuple(deps), py_spec_matcher, py_spec_original, warnings


def _has_repo_dockerfile(repo_dir: Path) -> bool:
    for candidate in repo_dir.rglob("Dockerfile*"):
        if ".git" in candidate.parts:
            continue
        if candidate.is_file():
            return True
    return False


def detect_env(repo_dir: str | Path) -> InstallPlan:
    """Inspect a checked-out repository directory and build an InstallPlan.

    Reads only text/AST/TOML/YAML manifests; never executes or imports repo code.
    Ignores any Dockerfile in the repository.
    """
    root = Path(repo_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository directory does not exist: {root}")

    ignored_dockerfile = _has_repo_dockerfile(root)

    req_file = root / "requirements.txt"
    pyproject_file = root / "pyproject.toml"
    setup_file = root / "setup.py"
    env_yml_file = root / "environment.yml"
    if not env_yml_file.is_file() and (root / "environment.yaml").is_file():
        env_yml_file = root / "environment.yaml"

    detected: list[str] = []
    warnings: list[str] = []
    matcher_specs: list[str] = []
    original_specs: list[str] = []

    req_deps: tuple[str, ...] = ()
    pyproject_deps: tuple[str, ...] = ()
    setup_deps: tuple[str, ...] = ()
    conda_deps: tuple[str, ...] = ()

    if req_file.is_file():
        detected.append("requirements.txt")
        req_deps = _parse_requirements_txt(req_file)

    if pyproject_file.is_file():
        detected.append("pyproject.toml")
        pyproject_deps, py_req, py_warns = _parse_pyproject_toml(pyproject_file)
        warnings.extend(py_warns)
        if py_req:
            matcher_specs.append(py_req)
            original_specs.append(py_req)

    if setup_file.is_file():
        detected.append("setup.py")
        setup_deps, setup_py_req, setup_warns = _parse_setup_py(setup_file)
        warnings.extend(setup_warns)
        if setup_py_req:
            matcher_specs.append(setup_py_req)
            original_specs.append(setup_py_req)

    if env_yml_file.is_file():
        detected.append(env_yml_file.name)
        conda_deps, conda_matcher, conda_orig, conda_warns = _parse_environment_yml(env_yml_file)
        warnings.extend(conda_warns)
        if conda_matcher and conda_orig:
            matcher_specs.append(conda_matcher)
            original_specs.append(conda_orig)

    if req_file.is_file():
        strategy: InstallStrategy = "requirements"
        primary_file: str | None = "requirements.txt"
        dependencies = req_deps
        install_commands: tuple[tuple[str, ...], ...] = (
            ("pip", "install", "--no-cache-dir", "-r", "requirements.txt"),
        )
    elif pyproject_file.is_file():
        strategy = "pyproject"
        primary_file = "pyproject.toml"
        dependencies = pyproject_deps
        install_commands = (("pip", "install", "--no-cache-dir", "."),)
    elif setup_file.is_file():
        strategy = "setup_py"
        primary_file = "setup.py"
        dependencies = setup_deps
        install_commands = (("pip", "install", "--no-cache-dir", "."),)
    elif env_yml_file.is_file():
        strategy = "conda"
        primary_file = env_yml_file.name
        dependencies = conda_deps
        install_commands = (("conda", "env", "create", "-f", env_yml_file.name),)
    else:
        strategy = "none"
        primary_file = None
        dependencies = ()
        install_commands = ()

    selected_python, _, unsupported_python = _select_python_version(matcher_specs)
    python_requires_text = "; ".join(original_specs) if original_specs else None
    base_image = f"python:{selected_python}-slim" if selected_python is not None else None

    if unsupported_python:
        warnings.append(
            f"Python constraint {python_requires_text!r} excludes all supported images "
            f"{SUPPORTED_PYTHON_VERSIONS}"
        )

    return InstallPlan(
        strategy=strategy,
        detected_files=tuple(detected),
        primary_file=primary_file,
        python_version=selected_python,
        base_image=base_image,
        python_requires=python_requires_text,
        unsupported_python=unsupported_python,
        dependencies=dependencies,
        install_commands=install_commands,
        ignored_dockerfile=ignored_dockerfile,
        warnings=tuple(warnings),
    )
