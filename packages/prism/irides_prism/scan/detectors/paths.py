# irides-prism: ignore-file
"""Path classification (fixtures, dependency manifests) and line helpers shared by the database detector."""

from __future__ import annotations

import re
from pathlib import Path


_FIXTURE_DIRS = frozenset({"tests", "test", "fixtures", "__tests__", "examples", "testdata"})
_MANIFEST_RE = re.compile(
    r"(?i)^(?:requirements[^/]*\.txt|pyproject\.toml|package\.json|go\.mod|pom\.xml|build\.gradle(?:\.kts)?|pipfile)$"
)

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
        or bool(re.search(r"\.(?:test|spec)\.[jt]sx?$", name))
    )


def is_manifest_path(rel: str) -> bool:
    return bool(_MANIFEST_RE.match(Path(rel).name))


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def truncate_words(text: str, limit: int = 80) -> str:
    """Truncate at a word boundary, appending an ellipsis."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if text[limit] != " " and " " in cut:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,;.") + "…"
