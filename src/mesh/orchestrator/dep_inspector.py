"""Static missing-dependency inspector for public repositories at a pinned commit.

Never executes or imports any code from the target repository.
"""

from __future__ import annotations

import ast
import contextlib
import posixpath
import re
import sys
import tomllib
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

import yaml

from mesh.contracts import Claim, RepoRef
from mesh.orchestrator.source_views import (
    DEFAULT_MAX_REPO_FILE_BYTES,
    InvalidCommitShaError,
    InvalidRepoPathError,
    RepoPreviewFetchError,
    RepoPreviewRateLimitError,
    fetch_github_repo_file_preview,
    validate_repo_relative_path,
)

MAX_INSPECTED_FILES = 25
MAX_IMPORT_DEPTH = 4
_PYTHON_BIN_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?$")
_DEP_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")

# Reviewed, exact-pinned PyPI packages for Python 3.10 (Option C: PyPI only).
REVIEWED_MISSING_DEP_ALLOWLIST: dict[str, str] = {
    "click": "click==8.3.1",
    "cv2": "opencv-python-headless==4.11.0.86",
    "dateutil": "python-dateutil==2.9.0.post0",
    "jinja2": "Jinja2==3.1.6",
    "joblib": "joblib==1.5.2",
    "matplotlib": "matplotlib==3.10.7",
    "networkx": "networkx==3.4.2",
    "numpy": "numpy==2.2.6",
    "packaging": "packaging==25.0",
    "pandas": "pandas==2.3.3",
    "PIL": "Pillow==12.0.0",
    "requests": "requests==2.32.5",
    "scipy": "scipy==1.15.3",
    "six": "six==1.17.0",
    "sklearn": "scikit-learn==1.7.2",
    "sympy": "sympy==1.14.0",
    "threadpoolctl": "threadpoolctl==3.6.0",
    "tqdm": "tqdm==4.67.1",
    "yaml": "PyYAML==6.0.3",
}

# Packages whose CPU-only wheels require download.pytorch.org (not in sandbox allowlist).
DISALLOWED_HOST_PACKAGES: dict[str, str] = {
    "torch": (
        "Not installable: CPU-only torch wheels require download.pytorch.org, "
        "which is not in the sandbox allowlist."
    ),
    "torchvision": (
        "Not installable: CPU-only torchvision wheels require download.pytorch.org, "
        "which is not in the sandbox allowlist."
    ),
    "torchaudio": (
        "Not installable: CPU-only torchaudio wheels require download.pytorch.org, "
        "which is not in the sandbox allowlist."
    ),
}

# Import-name -> known PyPI distribution names (PEP 503 normalized) for declared checks.
IMPORT_TO_DISTRIBUTIONS: dict[str, tuple[str, ...]] = {
    "bs4": ("beautifulsoup4",),
    "cv2": ("opencv-python", "opencv-python-headless", "opencv-contrib-python"),
    "dateutil": ("python-dateutil",),
    "dotenv": ("python-dotenv",),
    "PIL": ("pillow",),
    "pkg_resources": ("setuptools",),
    "sklearn": ("scikit-learn",),
    "yaml": ("pyyaml",),
}

_FALLBACK_STDLIB: frozenset[str] = frozenset(
    {
        "__future__",
        "abc",
        "argparse",
        "ast",
        "collections",
        "contextlib",
        "copy",
        "csv",
        "dataclasses",
        "datetime",
        "decimal",
        "enum",
        "functools",
        "glob",
        "hashlib",
        "io",
        "itertools",
        "json",
        "logging",
        "math",
        "multiprocessing",
        "os",
        "pathlib",
        "pickle",
        "platform",
        "pprint",
        "random",
        "re",
        "shutil",
        "signal",
        "socket",
        "sqlite3",
        "statistics",
        "string",
        "subprocess",
        "sys",
        "tempfile",
        "threading",
        "time",
        "traceback",
        "typing",
        "unittest",
        "urllib",
        "uuid",
        "warnings",
    }
)
STDLIB_MODULES: frozenset[str] = (
    frozenset(sys.stdlib_module_names) if hasattr(sys, "stdlib_module_names") else _FALLBACK_STDLIB
) | {"__future__"}

MANIFEST_CANDIDATES: tuple[str, ...] = (
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "environment.yml",
    "environment.yaml",
)

FileReadFn = Callable[[str], str | None]


@dataclass(frozen=True)
class MissingDepItem:
    """One missing import discovered by static analysis."""

    import_name: str
    package_spec: str | None
    package_name: str | None
    installable: bool
    reason: str | None
    referenced_in: tuple[str, ...] = ()
    claim_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "import_name": self.import_name,
            "package_spec": self.package_spec,
            "package_name": self.package_name,
            "installable": self.installable,
            "reason": self.reason,
            "referenced_in": list(self.referenced_in),
            "claim_ids": list(self.claim_ids),
        }


@dataclass(frozen=True)
class MissingDepsReport:
    """Result of checking a repository's entry scripts for undeclared imports."""

    status: Literal["ok", "error"]
    error: str | None = None
    manifests_found: tuple[str, ...] = ()
    inspected_files: tuple[str, ...] = ()
    items: tuple[MissingDepItem, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def installable_specs(self) -> list[str]:
        return sorted(
            {
                item.package_spec
                for item in self.items
                if item.installable and item.package_spec is not None
            }
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "error": self.error,
            "manifests_found": list(self.manifests_found),
            "inspected_files": list(self.inspected_files),
            "items": [item.to_dict() for item in self.items],
            "installable_specs": self.installable_specs,
            "warnings": list(self.warnings),
        }


def normalize_dist_name(name: str) -> str:
    """Normalize a Python distribution name per PEP 503."""
    return re.sub(r"[-_.]+", "-", name).lower().strip()


def package_name_from_spec(spec: str) -> str:
    """Extract the PEP 503 normalized package name from a requirement specifier."""
    match = _DEP_NAME_RE.match(spec)
    return normalize_dist_name(match.group(1)) if match else normalize_dist_name(spec)


def _extract_declared_from_requirements(text: str) -> set[str]:
    names: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        if " #" in line:
            line = line.split(" #", 1)[0].strip()
        match = _DEP_NAME_RE.match(line)
        if match:
            names.add(normalize_dist_name(match.group(1)))
    return names


def _extract_declared_from_pyproject(text: str) -> set[str]:
    names: set[str] = set()
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return names
    project = data.get("project")
    if isinstance(project, dict):
        deps = project.get("dependencies")
        if isinstance(deps, list):
            for entry in deps:
                if isinstance(entry, str):
                    names.add(package_name_from_spec(entry))
    tool = data.get("tool")
    if isinstance(tool, dict):
        poetry = tool.get("poetry")
        if isinstance(poetry, dict):
            pdeps = poetry.get("dependencies")
            if isinstance(pdeps, dict):
                for key in pdeps:
                    if isinstance(key, str) and key.lower() != "python":
                        names.add(normalize_dist_name(key))
    return names


def _extract_declared_from_setup_py(text: str) -> set[str]:
    names: set[str] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return names
    bindings: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                with contextlib.suppress(ValueError, TypeError):
                    bindings[target.id] = ast.literal_eval(node.value)
    for walk_node in ast.walk(tree):
        if isinstance(walk_node, ast.Call):
            for kw in walk_node.keywords:
                if kw.arg != "install_requires":
                    continue
                val: object | None = None
                if isinstance(kw.value, ast.Name) and kw.value.id in bindings:
                    val = bindings[kw.value.id]
                else:
                    try:
                        val = ast.literal_eval(kw.value)
                    except (ValueError, TypeError):
                        val = None
                if isinstance(val, (list, tuple)):
                    for item in val:
                        if isinstance(item, str):
                            names.add(package_name_from_spec(item))
    return names


def _extract_declared_from_conda_yml(text: str) -> set[str]:
    names: set[str] = set()
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return names
    if not isinstance(data, dict):
        return names
    deps = data.get("dependencies")
    if isinstance(deps, list):
        for item in deps:
            if isinstance(item, str) and not item.strip().lower().startswith("python"):
                names.add(package_name_from_spec(item))
            elif isinstance(item, dict):
                pip_deps = item.get("pip")
                if isinstance(pip_deps, list):
                    for pip_item in pip_deps:
                        if isinstance(pip_item, str):
                            names.add(package_name_from_spec(pip_item))
    return names


def _resolve_entry_script(claim: Claim) -> tuple[str | None, bool]:
    """Return (repo_relative_path, is_module) for a claim's entry argv."""
    argv = list(claim.entry.argv)
    if not argv:
        return None, False
    cwd = (claim.entry.cwd or ".").strip().replace("\\", "/")
    if cwd in {"", "."}:
        cwd = ""

    idx = 0
    first = PurePosixPath(argv[0].replace("\\", "/")).name.lower()
    if _PYTHON_BIN_RE.fullmatch(first) or first == "python.exe":
        idx = 1
        while idx < len(argv) and argv[idx].startswith("-"):
            opt = argv[idx]
            if opt == "-m" and idx + 1 < len(argv):
                mod_rel = argv[idx + 1].replace(".", "/")
                joined = posixpath.normpath(f"{cwd}/{mod_rel}.py") if cwd else f"{mod_rel}.py"
                return joined, True
            if opt in {"-c", "-W", "-X"}:
                if opt == "-c":
                    return None, False
                idx += 2
                continue
            idx += 1

    if idx >= len(argv):
        return None, False
    raw_target = argv[idx].replace("\\", "/")
    if not raw_target.endswith(".py"):
        return None, False
    joined = posixpath.normpath(f"{cwd}/{raw_target}") if cwd else posixpath.normpath(raw_target)
    return joined, False


def _candidate_local_paths(
    current_file: str,
    *,
    module_name: str | None,
    level: int,
) -> list[str]:
    base_dir = posixpath.dirname(current_file)
    if level > 0:
        anchor = base_dir
        for _ in range(level - 1):
            anchor = posixpath.dirname(anchor)
        rel_parts = module_name.split(".") if module_name else []
        target = posixpath.normpath("/".join(p for p in [anchor, *rel_parts] if p))
        if not target or target == "." or target.startswith(".."):
            return []
        return [f"{target}.py", f"{target}/__init__.py"]

    if not module_name:
        return []
    mod_path = module_name.replace(".", "/")
    candidates: list[str] = []
    if base_dir:
        candidates.extend([f"{base_dir}/{mod_path}.py", f"{base_dir}/{mod_path}/__init__.py"])
    candidates.extend([f"{mod_path}.py", f"{mod_path}/__init__.py"])
    # Preserve order while deduplicating.
    return list(dict.fromkeys(candidates))


def _is_declared(import_name: str, declared_dists: set[str]) -> bool:
    candidates = {normalize_dist_name(import_name)}
    for alias in IMPORT_TO_DISTRIBUTIONS.get(import_name, ()):
        candidates.add(normalize_dist_name(alias))
    if import_name in REVIEWED_MISSING_DEP_ALLOWLIST:
        candidates.add(package_name_from_spec(REVIEWED_MISSING_DEP_ALLOWLIST[import_name]))
    return any(c in declared_dists for c in candidates)


def _classify_missing_import(
    import_name: str,
    *,
    declared_dists: set[str],
    referenced_in: set[str],
    claim_ids: set[str],
) -> MissingDepItem:
    if import_name in DISALLOWED_HOST_PACKAGES:
        return MissingDepItem(
            import_name=import_name,
            package_spec=None,
            package_name=import_name,
            installable=False,
            reason=DISALLOWED_HOST_PACKAGES[import_name],
            referenced_in=tuple(sorted(referenced_in)),
            claim_ids=tuple(sorted(claim_ids)),
        )
    spec = REVIEWED_MISSING_DEP_ALLOWLIST.get(import_name)
    if spec is None:
        return MissingDepItem(
            import_name=import_name,
            package_spec=None,
            package_name=None,
            installable=False,
            reason="Not in reviewed dependency allowlist.",
            referenced_in=tuple(sorted(referenced_in)),
            claim_ids=tuple(sorted(claim_ids)),
        )
    pkg_name = package_name_from_spec(spec)
    if pkg_name in declared_dists:
        return MissingDepItem(
            import_name=import_name,
            package_spec=spec,
            package_name=pkg_name,
            installable=False,
            reason=f"Conflicts with already-declared package {pkg_name!r}.",
            referenced_in=tuple(sorted(referenced_in)),
            claim_ids=tuple(sorted(claim_ids)),
        )
    return MissingDepItem(
        import_name=import_name,
        package_spec=spec,
        package_name=pkg_name,
        installable=True,
        reason=None,
        referenced_in=tuple(sorted(referenced_in)),
        claim_ids=tuple(sorted(claim_ids)),
    )


def analyze_missing_deps(
    claims: list[Claim],
    read_file: FileReadFn,
    *,
    max_files: int = MAX_INSPECTED_FILES,
    max_depth: int = MAX_IMPORT_DEPTH,
) -> MissingDepsReport:
    """Analyze claims' entry scripts and local imports using the provided file reader.

    The reader should return the file text, or None if the file does not exist.
    Any exception raised by the reader is treated as a lookup failure (status='error'),
    never as "nothing missing".
    """
    manifests_found: list[str] = []
    declared_dists: set[str] = set()
    warnings: list[str] = []

    try:
        for manifest in MANIFEST_CANDIDATES:
            content = read_file(manifest)
            if content is None:
                continue
            manifests_found.append(manifest)
            if manifest == "requirements.txt":
                declared_dists |= _extract_declared_from_requirements(content)
            elif manifest == "pyproject.toml":
                declared_dists |= _extract_declared_from_pyproject(content)
            elif manifest == "setup.py":
                declared_dists |= _extract_declared_from_setup_py(content)
            else:
                declared_dists |= _extract_declared_from_conda_yml(content)

        queue: deque[tuple[str, int, str]] = deque()
        for claim in claims:
            entry_path, is_mod = _resolve_entry_script(claim)
            if entry_path is None:
                warnings.append(f"Could not resolve Python entry script for {claim.claim_id}.")
                continue
            if is_mod:
                alt = entry_path[:-3] + "/__init__.py"
                if read_file(entry_path) is not None:
                    queue.append((entry_path, 0, claim.claim_id))
                elif read_file(alt) is not None:
                    queue.append((alt, 0, claim.claim_id))
                else:
                    warnings.append(f"Entry module not found for {claim.claim_id}: {entry_path}")
            else:
                queue.append((entry_path, 0, claim.claim_id))

        inspected: list[str] = []
        seen_files: set[str] = set()
        missing_refs: dict[str, set[str]] = {}
        missing_claims: dict[str, set[str]] = {}

        while queue and len(seen_files) < max_files:
            rel_path, depth, claim_id = queue.popleft()
            try:
                norm_path = validate_repo_relative_path(rel_path).as_posix()
            except InvalidRepoPathError:
                continue
            if norm_path in seen_files:
                continue
            source = read_file(norm_path)
            if source is None:
                if depth == 0:
                    warnings.append(f"Entry script not found: {norm_path}")
                continue
            seen_files.add(norm_path)
            inspected.append(norm_path)

            try:
                tree = ast.parse(source, filename=norm_path)
            except SyntaxError:
                warnings.append(f"Could not parse Python syntax in {norm_path}.")
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        if not top or top in STDLIB_MODULES:
                            continue
                        local_hit: str | None = None
                        for cand in _candidate_local_paths(
                            norm_path, module_name=alias.name, level=0
                        ):
                            if read_file(cand) is not None:
                                local_hit = cand
                                break
                        if local_hit is None:
                            for cand in _candidate_local_paths(norm_path, module_name=top, level=0):
                                if read_file(cand) is not None:
                                    local_hit = cand
                                    break
                        if local_hit is not None:
                            if depth < max_depth and local_hit not in seen_files:
                                queue.append((local_hit, depth + 1, claim_id))
                            continue
                        if not _is_declared(top, declared_dists):
                            missing_refs.setdefault(top, set()).add(norm_path)
                            missing_claims.setdefault(top, set()).add(claim_id)

                elif isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        if depth < max_depth:
                            for cand in _candidate_local_paths(
                                norm_path, module_name=node.module, level=node.level
                            ):
                                if read_file(cand) is not None:
                                    if cand not in seen_files:
                                        queue.append((cand, depth + 1, claim_id))
                                    break
                        continue
                    if not node.module:
                        continue
                    top = node.module.split(".", 1)[0]
                    if not top or top in STDLIB_MODULES:
                        continue
                    local_hit = None
                    for cand in _candidate_local_paths(
                        norm_path, module_name=node.module, level=0
                    ):
                        if read_file(cand) is not None:
                            local_hit = cand
                            break
                    if local_hit is None:
                        for cand in _candidate_local_paths(norm_path, module_name=top, level=0):
                            if read_file(cand) is not None:
                                local_hit = cand
                                break
                    if local_hit is not None:
                        if depth < max_depth:
                            if local_hit not in seen_files:
                                queue.append((local_hit, depth + 1, claim_id))
                            for alias in node.names:
                                if alias.name == "*":
                                    continue
                                sub_mod = f"{node.module}.{alias.name}"
                                for sub_cand in _candidate_local_paths(
                                    norm_path, module_name=sub_mod, level=0
                                ):
                                    if read_file(sub_cand) is not None:
                                        if sub_cand not in seen_files:
                                            queue.append((sub_cand, depth + 1, claim_id))
                                        break
                        continue
                    if not _is_declared(top, declared_dists):
                        missing_refs.setdefault(top, set()).add(norm_path)
                        missing_claims.setdefault(top, set()).add(claim_id)

        if queue and len(seen_files) >= max_files:
            warnings.append(f"Stopped after inspecting {max_files} local file(s).")

        items = tuple(
            _classify_missing_import(
                imp,
                declared_dists=declared_dists,
                referenced_in=missing_refs[imp],
                claim_ids=missing_claims[imp],
            )
            for imp in sorted(missing_refs)
        )
        return MissingDepsReport(
            status="ok",
            error=None,
            manifests_found=tuple(manifests_found),
            inspected_files=tuple(inspected),
            items=items,
            warnings=tuple(warnings),
        )
    except (
        RepoPreviewRateLimitError,
        RepoPreviewFetchError,
        InvalidCommitShaError,
        OSError,
        RuntimeError,
    ) as exc:
        return MissingDepsReport(
            status="error",
            error=str(exc) or type(exc).__name__,
        )


def inspect_job_missing_deps(
    repo: RepoRef | None,
    claims: list[Claim],
    *,
    checkout_dir: Path | None = None,
    max_bytes: int = DEFAULT_MAX_REPO_FILE_BYTES,
) -> MissingDepsReport:
    """Inspect a job's repo at its pinned commit (local checkout if present, else public GitHub)."""
    if repo is None:
        return MissingDepsReport(
            status="error",
            error="No repository URL or pinned commit is attached to this job.",
        )

    cache: dict[str, str | None] = {}

    def _read(rel_path: str) -> str | None:
        if rel_path in cache:
            return cache[rel_path]
        if checkout_dir is not None and checkout_dir.is_dir():
            try:
                norm = validate_repo_relative_path(rel_path)
            except InvalidRepoPathError:
                cache[rel_path] = None
                return None
            full = (checkout_dir / Path(*norm.parts)).resolve()
            if not full.is_relative_to(checkout_dir.resolve()) or not full.is_file():
                cache[rel_path] = None
                return None
            text = full.read_text(encoding="utf-8", errors="replace")[:max_bytes]
            cache[rel_path] = text
            return text
        try:
            _rel, content, _truncated = fetch_github_repo_file_preview(
                repo.url,
                repo.commit,
                rel_path,
                max_bytes=max_bytes,
            )
        except FileNotFoundError:
            cache[rel_path] = None
            return None
        cache[rel_path] = content
        return content

    return analyze_missing_deps(claims, _read)
