"""Project layout resolution for single projects, multi-folder inputs, and monorepos."""

from __future__ import annotations

import fnmatch
import json
import os
from pathlib import Path
from typing import Iterable, List, Literal, Optional, Sequence
import yaml

try:
    import tomllib
except ImportError:  # pragma: no cover - Python <3.11 fallback
    import tomli as tomllib  # type: ignore[no-redef]

from .models import ProjectTarget
from .security import is_excluded_dir


PROJECT_MARKER_FILES = frozenset(
    {
        "pyproject.toml",
        "setup.py",
        "package.json",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "Cargo.toml",
        "Gemfile",
        "composer.json",
        "dbt_project.yml",
        "Dockerfile",
        "requirements.txt",
    }
)

MONOREPO_SKIP_TOP_DIRS = frozenset(
    {
        "tests",
        "test",
        "__tests__",
        "docs",
        "doc",
        "examples",
        "example",
        "scripts",
        "script",
        "infra",
        "storage",
        "tmp",
        ".github",
        ".gitlab",
    }
)


def _load_ignore_patterns(root: Path) -> List[str]:
    ignore_file = root / ".iridesignore"
    if not ignore_file.is_file():
        return []
    patterns: List[str] = []
    for line in ignore_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        cleaned = line.strip()
        if cleaned and not cleaned.startswith("#"):
            patterns.append(cleaned.rstrip("/"))
    return patterns


def _is_ignored(rel_path: str, patterns: Sequence[str]) -> bool:
    if not patterns:
        return False
    parts = rel_path.split("/")
    for pattern in patterns:
        if fnmatch.fnmatch(rel_path, pattern) or any(fnmatch.fnmatch(p, pattern) for p in parts):
            return True
    return False


def _has_project_marker(directory: Path) -> bool:
    return any((directory / marker).is_file() for marker in PROJECT_MARKER_FILES)


def _workspace_globs_from_root(root: Path) -> List[str]:
    globs: List[str] = []

    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            workspaces = data.get("workspaces")
            if isinstance(workspaces, list):
                globs.extend(str(item) for item in workspaces if isinstance(item, str))
            elif isinstance(workspaces, dict) and isinstance(workspaces.get("packages"), list):
                globs.extend(str(item) for item in workspaces["packages"] if isinstance(item, str))
        except Exception:
            pass

    pnpm_ws = root / "pnpm-workspace.yaml"
    if pnpm_ws.is_file():
        try:
            data = yaml.safe_load(pnpm_ws.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("packages"), list):
                globs.extend(str(item) for item in data["packages"] if isinstance(item, str))
        except Exception:
            pass

    cargo_toml = root / "Cargo.toml"
    if cargo_toml.is_file():
        try:
            data = tomllib.loads(cargo_toml.read_text(encoding="utf-8"))
            ws = data.get("workspace")
            if isinstance(ws, dict) and isinstance(ws.get("members"), list):
                globs.extend(str(item) for item in ws["members"] if isinstance(item, str))
        except Exception:
            pass

    return [g.strip() for g in globs if g.strip() and not g.strip().startswith("!")]


def _expand_workspace_globs(root: Path, globs: Sequence[str], ignore_patterns: Sequence[str]) -> List[Path]:
    found: List[Path] = []
    seen: set[Path] = set()
    for pattern in globs:
        for candidate in sorted(root.glob(pattern)):
            if not candidate.is_dir():
                continue
            resolved = candidate.resolve()
            if not resolved.is_relative_to(root.resolve()):
                continue
            rel = resolved.relative_to(root.resolve()).as_posix()
            if is_excluded_dir(candidate.name) or _is_ignored(rel, ignore_patterns):
                continue
            if resolved not in seen:
                seen.add(resolved)
                found.append(resolved)
    return found


def _discover_subprojects(root: Path, ignore_patterns: Sequence[str], max_depth: int = 3) -> List[Path]:
    """Find shallowest autonomous subproject roots up to `max_depth`."""
    resolved_root = root.resolve()
    discovered: List[Path] = []

    for current, dirnames, _ in os.walk(resolved_root):
        current_path = Path(current)
        rel_path = current_path.relative_to(resolved_root)
        depth = len(rel_path.parts)

        # Prune excluded / ignored / non-project directories
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not is_excluded_dir(d)
            and not d.startswith(".")
            and (depth > 0 or d.lower() not in MONOREPO_SKIP_TOP_DIRS)
            and not _is_ignored(
                (rel_path / d).as_posix() if depth > 0 else d, ignore_patterns
            )
        )

        if depth == 0:
            continue

        if _has_project_marker(current_path):
            discovered.append(current_path)
            # Keep shallowest project root; do not descend into its internal subpackages
            dirnames[:] = []
            continue

        if depth >= max_depth:
            dirnames[:] = []

    return sorted(discovered)


class ProjectLayoutResolver:
    """Resolve one or more input directories into concrete ProjectTarget entries."""

    def resolve(
        self,
        root: Path,
        *,
        mode: Literal["auto", "single", "monorepo"] = "auto",
        project_dirs: Optional[Sequence[str]] = None,
        repository: Optional[str] = None,
    ) -> List[ProjectTarget]:
        repo_root = root.resolve()
        if not repo_root.is_dir():
            raise FileNotFoundError(f"Target directory not found: {root}")

        ignore_patterns = _load_ignore_patterns(repo_root)

        if project_dirs:
            targets: List[ProjectTarget] = []
            for raw_dir in project_dirs:
                candidate = (repo_root / raw_dir).resolve() if not Path(raw_dir).is_absolute() else Path(raw_dir).resolve()
                if not candidate.is_dir():
                    raise FileNotFoundError(f"Configured project directory not found: {raw_dir}")
                if not candidate.is_relative_to(repo_root):
                    raise ValueError(f"Project directory '{raw_dir}' must be inside '{repo_root}'.")
                rel = "." if candidate == repo_root else candidate.relative_to(repo_root).as_posix()
                pid = repo_root.name if rel == "." else candidate.name
                targets.append(
                    ProjectTarget(
                        project_id=pid,
                        root_path=candidate,
                        repo_root=repo_root,
                        relative_path=rel,
                        repository=repository,
                    )
                )
            return self._dedup_project_ids(targets)

        if mode == "single":
            return [
                ProjectTarget(
                    project_id=repo_root.name,
                    root_path=repo_root,
                    repo_root=repo_root,
                    relative_path=".",
                    repository=repository,
                )
            ]

        workspace_globs = _workspace_globs_from_root(repo_root)
        if workspace_globs:
            ws_dirs = _expand_workspace_globs(repo_root, workspace_globs, ignore_patterns)
            if ws_dirs:
                return self._build_targets(repo_root, ws_dirs, repository)

        root_has_marker = _has_project_marker(repo_root)
        subprojects = _discover_subprojects(repo_root, ignore_patterns)

        if mode == "monorepo":
            if subprojects:
                return self._build_targets(repo_root, subprojects, repository)
            return [
                ProjectTarget(
                    project_id=repo_root.name,
                    root_path=repo_root,
                    repo_root=repo_root,
                    relative_path=".",
                    repository=repository,
                )
            ]

        # mode == "auto"
        if not root_has_marker and len(subprojects) >= 2:
            return self._build_targets(repo_root, subprojects, repository)

        return [
            ProjectTarget(
                project_id=repo_root.name,
                root_path=repo_root,
                repo_root=repo_root,
                relative_path=".",
                repository=repository,
            )
        ]

    def _build_targets(
        self, repo_root: Path, project_paths: Iterable[Path], repository: Optional[str]
    ) -> List[ProjectTarget]:
        targets = []
        for path in project_paths:
            rel = path.relative_to(repo_root).as_posix()
            targets.append(
                ProjectTarget(
                    project_id=path.name,
                    root_path=path,
                    repo_root=repo_root,
                    relative_path=rel,
                    repository=repository,
                )
            )
        return self._dedup_project_ids(targets)

    @staticmethod
    def _dedup_project_ids(targets: List[ProjectTarget]) -> List[ProjectTarget]:
        counts: dict[str, int] = {}
        for t in targets:
            counts[t.project_id] = counts.get(t.project_id, 0) + 1
        result: List[ProjectTarget] = []
        for t in targets:
            if counts[t.project_id] > 1 and t.relative_path != ".":
                updated = t.model_copy(
                    update={"project_id": t.relative_path.replace("/", "-")}
                )
                result.append(updated)
            else:
                result.append(t)
        return result
