"""Deterministic verification of AI citations: the cited file, line and quote must exist in the scanned project."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, FrozenSet, Optional, Sequence, Tuple, Union

from ..scan.context import ScanContext

_WINDOW = 2  # lines before/after the cited line that may contain the quote
_MAX_QUOTE_CHARS = 300
_MIN_QUOTE_CHARS = 3
_MIN_IDENTIFIER_CHARS = 3
_WS_RE = re.compile(r"\s+")
_IDENTIFIER_RE = re.compile(r"^[\w.$\-\"\[\]` {}]+$")

#: An identifier is either a string (must appear) or a tuple of alternatives (one of them must appear).
Identifier = Union[str, Tuple[str, ...], None]


def _normalize(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


@lru_cache(maxsize=1)
def known_db_types() -> FrozenSet[str]:
    """Database types the detectors know (technology mapping, URI schemes and engines found by scanners)."""
    from ..scan.detectors.database import _TECH_TO_DB_TYPE
    from ..security import _SCHEME_TO_DB_TYPE

    return frozenset(_TECH_TO_DB_TYPE.values()) | frozenset(_SCHEME_TO_DB_TYPE.values()) | {"athena", "dynamodb"}


def db_type_aliases(db_type: str) -> Tuple[str, ...]:
    """Spellings of a db type that may legitimately appear in code (``postgres`` -> ``postgresql``...)."""
    from ..scan.detectors.database import _TECH_TO_DB_TYPE
    from ..security import _SCHEME_TO_DB_TYPE

    names = {db_type}
    names.update(k for k, v in _SCHEME_TO_DB_TYPE.items() if v == db_type and "+" not in k)
    names.update(k.replace("aws-", "") for k, v in _TECH_TO_DB_TYPE.items() if v == db_type)
    return tuple(sorted(names))


@lru_cache(maxsize=1)
def known_categories() -> FrozenSet[str]:
    """Technology categories present in the detector catalog (lowercase)."""
    from ..scan.detectors.technology import _load_catalog

    return frozenset(str(t.get("category", "")).lower() for t in _load_catalog() if t.get("category"))


def canonical_category(category: str) -> Optional[str]:
    """Catalog spelling of ``category`` (case-insensitive) or ``None`` when unknown."""
    from ..scan.detectors.technology import _load_catalog

    for t in _load_catalog():
        if str(t.get("category", "")).lower() == category.strip().lower():
            return str(t["category"])
    return None


def resolve_cited_path(ctx: ScanContext, path: Any) -> Tuple[Optional[Path], Optional[str], str]:
    """Map an AI-cited path to a scanned file of the project.

    Returns ``(file_path, error, normalized_rel)``; ``file_path`` is a key usable with ``ctx.read_text``.
    Rejects absolute paths, ``..`` traversal, NUL bytes, symlinks resolving outside the project root and any file
    the scanner itself skips (excluded directories, sensitive files, ignore-file marker, binaries, symlinks).
    """
    if not isinstance(path, str) or not path.strip():
        return None, "missing path", ""
    raw = path.strip()
    if "\x00" in raw:
        return None, "invalid path", ""
    posix = raw.replace("\\", "/")
    if posix.startswith("/") or re.match(r"^[A-Za-z]:", posix) or os.path.isabs(raw):
        return None, "absolute path", ""
    parts = [p for p in posix.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None, "path traversal", ""
    rel = "/".join(parts)
    root = ctx.root_path
    candidate = root.joinpath(*parts)
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root)
    except (OSError, ValueError, RuntimeError):
        return None, "path escapes the project root", rel
    if not ctx.has_file(candidate):
        return None, "file not found among scanned files", rel
    return candidate, None, rel


def _appears(window_lower: str, ident: str) -> bool:
    pattern = r"(?<![\w])" + re.escape(ident.lower()) + r"(?![\w])"
    return re.search(pattern, window_lower) is not None


def _identifier_error(ident: str) -> Optional[str]:
    if len(ident.strip()) < _MIN_IDENTIFIER_CHARS or not _IDENTIFIER_RE.match(ident.strip()):
        return f"invalid identifier {ident.strip()[:40]!r}"
    return None


def check_citation(
    ctx: ScanContext,
    path: Any,
    line: Any,
    quote: Any,
    identifiers: Sequence[Identifier] = (),
    required: Sequence[Identifier] = (),
) -> Optional[str]:
    """Return ``None`` when the citation holds, otherwise a short reason why it was rejected.

    ``identifiers`` and ``required`` are all-of lists: *every* non-empty entry (the claimed table / schema /
    instance / host / technology name) must be a valid identifier (>= 3 chars, plain identifier charset) and appear
    with word boundaries, case-insensitively, in the quote window. An entry may be a tuple of alternatives.
    """
    file_path, error, _ = resolve_cited_path(ctx, path)
    if file_path is None:
        return error
    if isinstance(line, bool) or not isinstance(line, int) or line < 1:
        return "invalid line"
    if not isinstance(quote, str):
        return "missing quote"
    norm_quote = _normalize(quote)
    if len(norm_quote) < _MIN_QUOTE_CHARS or len(norm_quote) > _MAX_QUOTE_CHARS:
        return "quote is empty or too long"
    text = ctx.read_text(file_path)
    if text is None:
        return "file not readable"
    lines = text.splitlines()
    if line > len(lines):
        return "line out of range"
    window = _normalize("\n".join(lines[max(0, line - 1 - _WINDOW) : line + _WINDOW]))
    if norm_quote not in window and norm_quote.lower() not in window.lower():
        return "quote not found near the cited line"
    window_lower = window.lower()
    for entry in (*identifiers, *required):
        if entry is None:
            continue
        alternatives = (entry,) if isinstance(entry, str) else tuple(entry)
        alternatives = tuple(a for a in alternatives if isinstance(a, str) and a.strip())
        if not alternatives:
            continue
        for alt in alternatives:
            bad = _identifier_error(alt)
            if bad and len(alternatives) == 1:
                return bad
        valid = [a.strip() for a in alternatives if not _identifier_error(a)]
        if not valid:
            return f"invalid identifier {alternatives[0][:40]!r}"
        if not any(_appears(window_lower, a) for a in valid):
            return f"identifier {valid[0]!r} not found near the cited line"
    return None


def verify_citation(
    ctx: ScanContext,
    path: Any,
    line: Any,
    quote: Any,
    identifiers: Sequence[Identifier] = (),
    required: Sequence[Identifier] = (),
) -> bool:
    """True when ``quote`` occurs (whitespace-normalised, case-sensitive then case-insensitive) within ±2 lines of
    ``line`` (1-based) in the project file ``path`` and every claimed identifier appears in that window (see
    :func:`check_citation`)."""
    return check_citation(ctx, path, line, quote, identifiers, required) is None
