"""Project layout resolution for single projects, multi-folder inputs, and monorepos."""

from __future__ import annotations

import fnmatch
import json
import os
import tomllib
from pathlib import Path
from typing import Iterable, List, Literal, Optional, Sequence, Tuple
import yaml
from pydantic import BaseModel

from irides_core import (
    PRISM_DISCOVERY_DEFAULT_MAX_DEPTH,
    PRISM_DISCOVERY_MAX_MAX_DEPTH,
    PRISM_DISCOVERY_MIN_MAX_DEPTH,
)

from ..models import ProjectTarget
from ..security import is_excluded_dir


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

# Glob patterns (fnmatch, case-sensitive) for Dockerfile variants that also mark a
# project directory, e.g. ``Dockerfile.workflow-trigger`` or ``api.Dockerfile``.
PROJECT_MARKER_GLOBS = ("Dockerfile.*", "*.Dockerfile")

# Conventional container folders. When a marker is found directly inside one of
# these (and its parent is not the repo root), the parent directory is the project
# root rather than the container folder itself (e.g. ``worker/src/requirements.txt``).
CONTAINER_DIR_NAMES = frozenset({"src", "app", "docker", "deploy", "deployment"})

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
    if any((directory / marker).is_file() for marker in PROJECT_MARKER_FILES):
        return True
    try:
        for entry in directory.iterdir():
            if entry.is_file() and any(
                fnmatch.fnmatchcase(entry.name, pattern) for pattern in PROJECT_MARKER_GLOBS
            ):
                return True
    except OSError:
        return False
    return False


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


#: Default maximum directory depth (below the scan root) searched for subprojects in auto/monorepo mode.
DEFAULT_DISCOVERY_MAX_DEPTH = PRISM_DISCOVERY_DEFAULT_MAX_DEPTH
#: Accepted range for the configurable discovery depth.
MIN_DISCOVERY_MAX_DEPTH = PRISM_DISCOVERY_MIN_MAX_DEPTH
MAX_DISCOVERY_MAX_DEPTH = PRISM_DISCOVERY_MAX_MAX_DEPTH

#: Extensions that make a directory "look like code" (see :func:`_looks_like_code`).
CODE_FILE_EXTENSIONS = frozenset({".py", ".js", ".ts", ".go", ".java", ".php", ".rb", ".rs", ".sql"})
#: Maximum number of skipped directories listed in report warnings before summarising.
MAX_SKIPPED_WARNINGS = 20


class SkippedDirectory(BaseModel):
    """A directory that subproject discovery did not descend into."""

    path: Path
    reason: Literal["depth_limit"]


def _is_build_file(name: str) -> bool:
    return fnmatch.fnmatchcase(name, "Dockerfile*") or fnmatch.fnmatchcase(name, "requirements*.txt")


def _looks_like_code(directory: Path) -> bool:
    """Cheap heuristic (direct children + one level): does `directory` probably contain code?

    True when it has a ``src`` subdirectory, a direct file with a code extension
    (``CODE_FILE_EXTENSIONS``), or a ``Dockerfile*`` / ``requirements*.txt`` file in the
    directory itself or in a direct child directory.
    """
    try:
        for entry in directory.iterdir():
            if entry.is_dir():
                if entry.name == "src":
                    return True
                if entry.name.startswith(".") or is_excluded_dir(entry.name):
                    continue
                try:
                    if any(c.is_file() and _is_build_file(c.name) for c in entry.iterdir()):
                        return True
                except OSError:
                    continue
            elif entry.is_file() and (
                entry.suffix in CODE_FILE_EXTENSIONS or _is_build_file(entry.name)
            ):
                return True
    except OSError:
        return False
    return False


def format_skipped_warnings(
    skipped: Sequence[SkippedDirectory],
    repo_root: Path,
    max_depth: int,
    limit: int = MAX_SKIPPED_WARNINGS,
) -> List[str]:
    """Render skipped directories as report warnings, capped at `limit` plus a summary line."""
    resolved_root = repo_root.resolve()
    lines: List[str] = []
    for item in skipped[:limit]:
        try:
            rel = item.path.resolve().relative_to(resolved_root).as_posix()
        except ValueError:
            rel = item.path.as_posix()
        lines.append(
            f"Subproject discovery skipped '{rel}': depth limit {max_depth} reached "
            "(raise --max-depth or pass --project-dir)"
        )
    if len(skipped) > limit:
        lines.append(f"... and {len(skipped) - limit} more directories skipped by the depth limit")
    return lines


def _discover_subprojects(
    root: Path,
    ignore_patterns: Sequence[str],
    max_depth: int = DEFAULT_DISCOVERY_MAX_DEPTH,
    *,
    collect_skipped: bool = False,
) -> Tuple[List[Path], List[SkippedDirectory]]:
    """Find shallowest autonomous subproject roots up to `max_depth`.

    Returns ``(roots, skipped)``. When `collect_skipped` is True, code-looking directories that lie
    just beyond the depth limit (reached but not descended into) are returned as
    ``SkippedDirectory(reason="depth_limit")``; otherwise `skipped` is empty and no code probing
    happens. Excluded, ignored and top-level skipped directories are never reported. Container
    folders (``src``, ``docker``...) are never reported on their own: their parent is.

    A directory at exactly `max_depth` whose only marker sits in a container child (depth
    ``max_depth + 1``) is still a project root (container hoisting across the boundary).
    """
    resolved_root = root.resolve()
    discovered: List[Path] = []
    candidates: List[SkippedDirectory] = []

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

        # Already inside a discovered (possibly hoisted) root: do not descend further
        if any(current_path.is_relative_to(found) for found in discovered):
            dirnames[:] = []
            continue

        if _has_project_marker(current_path):
            project_root = current_path
            if depth >= 2 and current_path.name.lower() in CONTAINER_DIR_NAMES:
                project_root = current_path.parent
            if project_root not in discovered:
                discovered.append(project_root)
            # Keep shallowest project root; do not descend into its internal subpackages
            dirnames[:] = []
            continue

        if depth >= max_depth:
            # Boundary hoisting: the marker may live in a container child one level past the limit
            # (depth >= 1 here, so the container's depth is >= 2 and the repo root is never hoisted).
            if any(
                d.lower() in CONTAINER_DIR_NAMES and _has_project_marker(current_path / d)
                for d in dirnames
            ):
                discovered.append(current_path)
                dirnames[:] = []
                continue
            if collect_skipped:
                # Container-named children are never reported on their own: report the parent.
                if any(d.lower() in CONTAINER_DIR_NAMES for d in dirnames):
                    if _looks_like_code(current_path):
                        candidates.append(SkippedDirectory(path=current_path, reason="depth_limit"))
                else:
                    candidates.extend(
                        SkippedDirectory(path=current_path / d, reason="depth_limit")
                        for d in dirnames
                        if _looks_like_code(current_path / d)
                    )
            dirnames[:] = []

    # Drop roots nested inside another root (e.g. found before a sibling was hoisted)
    final = sorted(
        d for d in discovered if not any(o != d and d.is_relative_to(o) for o in discovered)
    )
    # Filter candidates only after the walk: os.walk visits sorted siblings, so e.g. ``ci/`` can be
    # recorded before ``src/`` hoists the parent into a root; only then do we know it is covered.
    skipped: List[SkippedDirectory] = []
    seen: set[Path] = set()
    for c in candidates:
        if c.path in seen or any(c.path.is_relative_to(found) for found in final):
            continue
        seen.add(c.path)
        skipped.append(c)
    return final, skipped


class ProjectLayoutResolver:
    """Resolve one or more input directories into concrete ProjectTarget entries."""

    def resolve(
        self,
        root: Path,
        *,
        mode: Literal["auto", "single", "monorepo"] = "auto",
        project_dirs: Optional[Sequence[str]] = None,
        repository: Optional[str] = None,
        max_depth: int = DEFAULT_DISCOVERY_MAX_DEPTH,
    ) -> List[ProjectTarget]:
        return self.resolve_with_diagnostics(
            root, mode=mode, project_dirs=project_dirs, repository=repository, max_depth=max_depth
        )[0]

    def resolve_with_diagnostics(
        self,
        root: Path,
        *,
        mode: Literal["auto", "single", "monorepo"] = "auto",
        project_dirs: Optional[Sequence[str]] = None,
        repository: Optional[str] = None,
        max_depth: int = DEFAULT_DISCOVERY_MAX_DEPTH,
    ) -> tuple[List[ProjectTarget], List[SkippedDirectory]]:
        """Like :meth:`resolve`, also returning directories discovery skipped (depth limit).

        The skipped list is only populated when discovery drives the result (auto without a root
        marker, or monorepo without explicit project dirs / workspace globs).
        """
        if not MIN_DISCOVERY_MAX_DEPTH <= max_depth <= MAX_DISCOVERY_MAX_DEPTH:
            raise ValueError(
                f"max_depth must be between {MIN_DISCOVERY_MAX_DEPTH} and {MAX_DISCOVERY_MAX_DEPTH} (got {max_depth})."
            )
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
            return self._dedup_project_ids(targets), []

        def _root_target() -> List[ProjectTarget]:
            return [
                ProjectTarget(
                    project_id=repo_root.name,
                    root_path=repo_root,
                    repo_root=repo_root,
                    relative_path=".",
                    repository=repository,
                )
            ]

        if mode == "single":
            return _root_target(), []

        workspace_globs = _workspace_globs_from_root(repo_root)
        if workspace_globs:
            ws_dirs = _expand_workspace_globs(repo_root, workspace_globs, ignore_patterns)
            if ws_dirs:
                return self._build_targets(repo_root, ws_dirs, repository), []

        root_has_marker = _has_project_marker(repo_root)
        # In auto mode a marked root is a single project: discovery is not used, so no diagnostics.
        collect_skipped = mode == "monorepo" or not root_has_marker
        subprojects, skipped = _discover_subprojects(
            repo_root, ignore_patterns, max_depth, collect_skipped=collect_skipped
        )

        if mode == "monorepo":
            if subprojects:
                return self._build_targets(repo_root, subprojects, repository), skipped
            return _root_target(), skipped

        # mode == "auto"
        if not root_has_marker and len(subprojects) >= 2:
            return self._build_targets(repo_root, subprojects, repository), skipped

        return _root_target(), skipped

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
