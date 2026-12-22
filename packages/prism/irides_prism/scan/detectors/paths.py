# irides-prism: ignore-file
"""Path classification (fixtures, dependency manifests) and line helpers shared by the scan detectors and the LLM file selection."""

from __future__ import annotations

import bisect
import re
from pathlib import Path
from typing import List, Optional


# JavaScript/TypeScript source suffixes (shared by all detectors).
JS_TS_SUFFIXES = frozenset({".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"})

_FIXTURE_DIRS = frozenset({"tests", "test", "fixtures", "__tests__", "examples", "testdata"})
_MANIFEST_RE = re.compile(
    r"(?i)^(?:requirements[^/]*\.txt|pyproject\.toml|package\.json|go\.mod|pom\.xml|build\.gradle(?:\.kts)?|pipfile)$"
)

_JS_TEST_FILE_RE = re.compile(r"\.(?:test|spec)\.[mc]?[jt]sx?$")


def is_fixture_path(rel: str) -> bool:
    """True for evidence under tests/fixtures/examples-like paths or test-named files."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p and p != "."]
    if not parts:
        return False
    if any(p.lower() in _FIXTURE_DIRS for p in parts[:-1]):
        return True
    name = parts[-1].lower()
    return (
        name == "conftest.py"
        or (name.startswith("test_") and name.endswith(".py"))
        or name.endswith(("_test.py", "_test.go"))
        or bool(_JS_TEST_FILE_RE.search(name))
    )


def is_manifest_path(rel: str) -> bool:
    return bool(_MANIFEST_RE.match(Path(rel).name))


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


class LineIndex:
    """Lazy newline index: O(log n) line lookup per hit (keeps many-hit inputs linear). Same values as ``line_of``."""

    def __init__(self, text: str) -> None:
        self._text = text
        self._newlines: Optional[List[int]] = None

    def at(self, index: int) -> int:
        if self._newlines is None:
            newlines: List[int] = []
            pos = self._text.find("\n")
            while pos >= 0:
                newlines.append(pos)
                pos = self._text.find("\n", pos + 1)
            self._newlines = newlines
        return bisect.bisect_left(self._newlines, index) + 1


def truncate_words(text: str, limit: int = 80) -> str:
    """Truncate at a word boundary, appending an ellipsis."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if text[limit] != " " and " " in cut:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,;.") + "…"
