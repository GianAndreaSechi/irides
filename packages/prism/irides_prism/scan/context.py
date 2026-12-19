"""Shared file scanning context with security filtering and lazy cached reads."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, FrozenSet, Iterable, List, Optional, Protocol

from irides_core import ConfidenceLevel, TableUsageType

from ..security import is_allowed_scan_file, is_excluded_dir, is_sensitive_file


# Files carrying this marker near the top (e.g. rule/pattern definitions) are not scanned by any detector.
IGNORE_FILE_MARKER_RE = re.compile(
    r"(?m)^\s*(?:#|//|/\*+|<!--|--|;)\s*irides-prism:\s*ignore-file\b"
)
_IGNORE_HEAD_CHARS = 2000

#: Override files (``--override-file`` / ``irides.prism.yaml``) are curated input, never detection evidence.
OVERRIDE_FILE_NAMES = frozenset({"irides.prism.yaml", "irides.prism.yml"})


class AddInstanceFn(Protocol):
    """Callback registering a database instance observation (implemented by ``DatabaseDetector.detect``)."""

    def __call__(
        self,
        db_type: str,
        instance: Optional[str],
        host: Optional[str],
        port: Optional[int],
        confidence: ConfidenceLevel,
        path: str,
        *,
        environment: Optional[str] = None,
        symbol: Optional[str] = None,
        detail: Optional[str] = None,
        line: Optional[int] = None,
        dependency: bool = False,
    ) -> None: ...


class AddTableFn(Protocol):
    """Callback registering a table observation (implemented by ``DatabaseDetector.detect``)."""

    def __call__(
        self,
        table: str,
        *,
        schema_name: Optional[str] = None,
        instance: Optional[str] = None,
        db_type: Optional[str] = None,
        usage: Iterable[TableUsageType] = ("unknown",),
        confidence: ConfidenceLevel = "medium",
        path: str,
        symbol: Optional[str] = None,
        detail: Optional[str] = None,
        line: Optional[int] = None,
    ) -> None: ...


class NoteUnparsedFn(Protocol):
    """Callback recording a SQL-looking string that could not be parsed."""

    def __call__(self, path: str, line: int, snippet: str) -> None: ...


class ScanContext:
    """Walks a project directory once respecting security and size constraints."""

    def __init__(self, root_path: Path, exclude_paths: Iterable[Path] = ()):
        self.root_path = root_path.resolve()
        self._excluded_paths = frozenset(Path(p).resolve() for p in exclude_paths)
        self.files: List[Path] = []
        self._rel_map: Dict[Path, str] = {}
        self._text_cache: Dict[Path, Optional[str]] = {}
        self._file_set: FrozenSet[Path] = frozenset()
        self._collect_files()

    def _collect_files(self) -> None:
        collected: List[Path] = []
        # Symlinks are never followed: neither symlinked directories (os.walk default) nor symlinked files,
        # so content outside the project root can never be scanned or sent to an LLM through a link.
        for current, dirnames, filenames in os.walk(self.root_path, followlinks=False):
            current_path = Path(current)
            dirnames[:] = sorted(
                d for d in dirnames if not is_excluded_dir(d) and not (current_path / d).is_symlink()
            )
            for fname in sorted(filenames):
                if fname in OVERRIDE_FILE_NAMES:
                    continue
                file_path = current_path / fname
                if self._excluded_paths and file_path.resolve() in self._excluded_paths:
                    continue
                if file_path.is_symlink() or not self._inside_root(file_path):
                    continue
                if is_allowed_scan_file(file_path):
                    if self._has_ignore_marker(file_path):
                        continue
                    collected.append(file_path)
                    self._rel_map[file_path] = file_path.relative_to(self.root_path).as_posix()
        self.files = collected
        self._file_set = frozenset(collected)

    def _inside_root(self, file_path: Path) -> bool:
        try:
            resolved = file_path.resolve()
            resolved.relative_to(self.root_path)
        except (OSError, ValueError, RuntimeError):
            return False
        return not is_sensitive_file(resolved)

    def has_file(self, path: Path) -> bool:
        """True when ``path`` (absolute, inside the root) is one of the scanned files."""
        return path in self._file_set

    @staticmethod
    def _has_ignore_marker(file_path: Path) -> bool:
        try:
            with file_path.open("r", encoding="utf-8", errors="ignore") as fh:
                head = fh.read(_IGNORE_HEAD_CHARS)
        except OSError:
            return False
        return bool(IGNORE_FILE_MARKER_RE.search(head))

    def rel_path(self, path: Path) -> str:
        return self._rel_map.get(path) or path.relative_to(self.root_path).as_posix()

    def read_text(self, path: Path) -> Optional[str]:
        if path in self._text_cache:
            return self._text_cache[path]
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = None
        if text is not None and IGNORE_FILE_MARKER_RE.search(text[:_IGNORE_HEAD_CHARS]):
            text = None
        self._text_cache[path] = text
        return text

    def files_with_suffix(self, *suffixes: str) -> List[Path]:
        lowered = {s.lower() for s in suffixes}
        return [p for p in self.files if p.suffix.lower() in lowered]

    def files_named(self, *names: str) -> List[Path]:
        lowered = {n.lower() for n in names}
        return [p for p in self.files if p.name.lower() in lowered]
