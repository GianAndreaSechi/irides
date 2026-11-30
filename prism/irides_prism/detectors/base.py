"""Shared file scanning context with security filtering and lazy cached reads."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional

from ..security import is_allowed_scan_file, is_excluded_dir


class ScanContext:
    """Walks a project directory once respecting security and size constraints."""

    def __init__(self, root_path: Path):
        self.root_path = root_path.resolve()
        self.files: List[Path] = []
        self._rel_map: Dict[Path, str] = {}
        self._text_cache: Dict[Path, Optional[str]] = {}
        self._collect_files()

    def _collect_files(self) -> None:
        collected: List[Path] = []
        for current, dirnames, filenames in os.walk(self.root_path):
            dirnames[:] = sorted(d for d in dirnames if not is_excluded_dir(d))
            current_path = Path(current)
            for fname in sorted(filenames):
                file_path = current_path / fname
                if is_allowed_scan_file(file_path):
                    collected.append(file_path)
                    self._rel_map[file_path] = file_path.relative_to(self.root_path).as_posix()
        self.files = collected

    def rel_path(self, path: Path) -> str:
        return self._rel_map.get(path) or path.relative_to(self.root_path).as_posix()

    def read_text(self, path: Path) -> Optional[str]:
        if path in self._text_cache:
            return self._text_cache[path]
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = None
        self._text_cache[path] = text
        return text

    def files_with_suffix(self, *suffixes: str) -> List[Path]:
        lowered = {s.lower() for s in suffixes}
        return [p for p in self.files if p.suffix.lower() in lowered]

    def files_named(self, *names: str) -> List[Path]:
        lowered = {n.lower() for n in names}
        return [p for p in self.files if p.name.lower() in lowered]
