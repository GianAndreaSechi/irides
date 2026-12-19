# irides-prism: ignore-file
"""Safe matching of model-provided patterns (agent ``grep`` and ``suggested_rules``).

Patterns coming from an LLM are untrusted: Python's backtracking ``re`` must never run them. This module uses
``google-re2`` (linear-time, bounded memory) when it is installed (``irides-prism[agent]`` / ``irides-enrichment[agent]``); otherwise it falls back to
case-insensitive PLAIN SUBSTRING matching only. There is no fallback to ``re`` for such patterns. A stricter static
validator (:func:`regex_problem`) additionally rejects risky shapes as defence in depth.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Optional



def _load_sre() -> "tuple[Any, Any]":
    """The regex parser/constants modules used by the static validator: ``re._parser``/``re._constants`` (3.11+), the
    legacy ``sre_parse``/``sre_constants`` otherwise, or ``(None, None)`` when neither exists (the validator then fails
    closed, see :func:`regex_problem`)."""
    try:
        from re import _constants, _parser  # type: ignore[attr-defined]

        return _parser, _constants
    except ImportError:
        pass
    try:  # pragma: no cover - older interpreters
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            import sre_constants  # type: ignore[import-not-found]
            import sre_parse  # type: ignore[import-not-found]

        return sre_parse, sre_constants
    except ImportError:  # pragma: no cover - interpreter without either module
        return None, None


_sre_parse, _sre_constants = _load_sre()

try:
    import re2  # google-re2
except Exception:  # not installed (or failed to load): substring matching only
    re2 = None  # type: ignore[assignment]

ENGINE_RE2 = "re2"
ENGINE_SUBSTRING = "substring"

MAX_PATTERN_CHARS = 200
MAX_QUANTIFIERS = 3
RE2_MAX_MEM = 8 * 1024 * 1024
_REGEX_META = set("\\.^$*+?{}[]()|")


class PatternError(ValueError):
    """The pattern is refused (invalid, too long, risky or not supported by the engine)."""


def re2_available() -> bool:
    return re2 is not None


def engine_name() -> str:
    """Engine used for patterns with regex syntax right now."""
    return ENGINE_RE2 if re2 is not None else ENGINE_SUBSTRING


# --------------------------------------------------------------------------------------------------------------
# Static validator (defence in depth)
# --------------------------------------------------------------------------------------------------------------
_REPEATS = tuple(
    getattr(_sre_constants, n)
    for n in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT")
    if _sre_constants is not None and hasattr(_sre_constants, n)
)


def _children(op: Any, av: Any) -> list:
    if op in _REPEATS:
        return [av[2]]
    if op == _sre_constants.SUBPATTERN:
        return [av[-1]]
    if op == _sre_constants.BRANCH:
        return list(av[1])
    if op in (_sre_constants.ASSERT, _sre_constants.ASSERT_NOT):
        return [av[1]]
    if op == getattr(_sre_constants, "ATOMIC_GROUP", object()):
        return [av]
    if op == _sre_constants.GROUPREF_EXISTS:
        return [p for p in av[1:] if p is not None]
    return []


def _walk(items: Any) -> Any:
    for op, av in items:
        yield op, av
        for child in _children(op, av):
            yield from _walk(child)


def _is_quantifier(op: Any, av: Any) -> bool:
    """Any repeat that can match more than once (``*``, ``+``, ``{n,m}`` with m > 1)."""
    return op in _REPEATS and av[1] > 1


def regex_problem(pattern: Any) -> Optional[str]:
    """Why ``pattern`` is refused (invalid, too long, nested quantifiers, alternation under a quantifier, back-references,
    more than ``MAX_QUANTIFIERS`` quantifiers), else ``None``."""
    if not isinstance(pattern, str) or not pattern:
        return "pattern must be a non-empty string"
    if len(pattern) > MAX_PATTERN_CHARS:
        return f"pattern too long (max {MAX_PATTERN_CHARS} chars)"
    if "\x00" in pattern:
        return "invalid pattern"
    if _sre_parse is None or _sre_constants is None:  # fail closed: cannot analyse the pattern, so only literals are allowed
        return "regex validation is unavailable on this Python; only plain text patterns are allowed"
    try:
        parsed = _sre_parse.parse(pattern)
        re.compile(pattern)  # syntax check only; never used to match model-provided text
    except (re.error, RecursionError, OverflowError, ValueError) as exc:
        return f"invalid regular expression: {exc}"
    quantifiers = 0
    for op, av in _walk(parsed):
        if op in (_sre_constants.GROUPREF, _sre_constants.GROUPREF_EXISTS):
            return "back-references are not allowed"
        if _is_quantifier(op, av):
            quantifiers += 1
            body = list(_walk(av[2]))
            if any(o == _sre_constants.BRANCH for o, _ in body):
                return "alternation under a quantifier is not allowed"
            if any(_is_quantifier(o, a) for o, a in body):
                return "nested quantifiers are not allowed"
    if quantifiers > MAX_QUANTIFIERS:
        return f"too many quantifiers (max {MAX_QUANTIFIERS})"
    return None


# --------------------------------------------------------------------------------------------------------------
# Compilation
# --------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SafePattern:
    """A compiled model-provided pattern. ``search(text)`` is linear-time (re2) or a substring test."""

    pattern: str
    engine: str
    search: Callable[[str], bool]
    literal: bool = False
    """True when the pattern is matched as plain text."""
    degraded: bool = False
    """True when the pattern has regex syntax that could not be interpreted (re2 not installed)."""


def _is_plain(pattern: str) -> bool:
    return not (set(pattern) & _REGEX_META)


def compile_safe(pattern: Any) -> SafePattern:
    """Compile an untrusted pattern for case-insensitive search. Raises :class:`PatternError` when refused.

    * Plain text (no regex syntax): substring match, whatever engine is installed.
    * Regex syntax with ``google-re2``: validated statically, then compiled by re2 with a memory cap; patterns re2
      cannot compile are refused (no fallback to ``re``).
    * Regex syntax without ``google-re2``: the text is searched literally (substring); the pattern is NOT run
      through ``re`` (``SafePattern.degraded`` is true so callers can tell the model).
    """
    if not isinstance(pattern, str) or not pattern:
        raise PatternError("pattern must be a non-empty string")
    if len(pattern) > MAX_PATTERN_CHARS or "\x00" in pattern:
        raise PatternError(f"pattern too long (max {MAX_PATTERN_CHARS} chars) or invalid")
    if _is_plain(pattern):
        needle = pattern.lower()
        return SafePattern(pattern, ENGINE_SUBSTRING, lambda text: needle in text.lower(), literal=True)
    if re2 is None:
        # substring-only mode: the text is searched literally, regex syntax is not interpreted
        needle = pattern.lower()
        return SafePattern(pattern, ENGINE_SUBSTRING, lambda text: needle in text.lower(), literal=True, degraded=True)
    problem = regex_problem(pattern)
    if problem:
        raise PatternError(problem)
    try:
        options = re2.Options()
        options.max_mem = RE2_MAX_MEM
        options.case_sensitive = False
        options.log_errors = False
        compiled = re2.compile(pattern, options)
    except Exception as exc:  # re2 refuses e.g. back-references, lookarounds, huge repetitions
        raise PatternError(f"pattern not supported by re2: {str(exc)[:120]}") from None
    return SafePattern(pattern, ENGINE_RE2, lambda text: compiled.search(text) is not None)
