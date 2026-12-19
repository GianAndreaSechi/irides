# irides-prism: ignore-file
"""Read-only repository tools for the prism agent, confined to a :class:`ScanContext`.

The tools never touch the filesystem directly: they only see ``ctx.files`` (symlinks, sensitive files, excluded
directories and binary files are already filtered out by the scanner) and read content through ``ctx.read_text``.
Cited paths must pass :func:`verification.resolve_cited_path` (no absolute paths, ``..``, NUL or escapes).
There is no network access, no write access and no shell. File content is redacted *before* it is windowed,
searched or returned, so neither ``read_file`` nor ``grep`` can reveal a secret value.
"""

from __future__ import annotations

import fnmatch
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from irides_core.ai.agent import ToolSpec

from ..scan.context import ScanContext
from ..safe_regex import MAX_PATTERN_CHARS, PatternError, compile_safe, regex_problem  # noqa: F401 (re-export)
from ..security import redact_secrets
from .verification import resolve_cited_path

MAX_LIST_LIMIT = 200
MAX_READ_LINES = 200
MAX_READ_CHARS = 20 * 1024
MAX_READ_LINE_CHARS = 500
MAX_GREP_RESULTS = 100
MAX_GREP_LINE_CHARS = 300
MAX_MATCH_LINE_CHARS = 300  # lines are cut to this length before a regex runs on them
MAX_GREP_FILE_CHARS = 1_000_000  # larger files are skipped by grep
GREP_TIME_BUDGET_SECONDS = 1.5
_CACHE_FILES = 256


class ToolError(Exception):
    """Invalid tool request (reported to the model as an error message)."""


# --------------------------------------------------------------------------------------------------------------
# Argument helpers
# --------------------------------------------------------------------------------------------------------------
def _opt_str(args: Dict[str, Any], key: str, cap: int = 300) -> Optional[str]:
    value = args.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ToolError(f"'{key}' must be a string")
    if "\x00" in value or len(value) > cap:
        raise ToolError(f"'{key}' is invalid or too long")
    return value


def _int_arg(args: Dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    value = args.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        raise ToolError(f"'{key}' must be an integer")
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        value = int(value)
    if not isinstance(value, int):
        raise ToolError(f"'{key}' must be an integer")
    return max(lo, min(hi, value))


def _clean_prefix(prefix: str) -> str:
    posix = prefix.replace("\\", "/")
    if posix.startswith("/") or re.match(r"^[A-Za-z]:", posix):
        raise ToolError("absolute paths are not allowed")
    parts = [p for p in posix.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ToolError("path traversal is not allowed")
    return "/".join(parts) + ("/" if posix.endswith("/") and parts else "")


def _glob_matches(rel: str, glob: Optional[str]) -> bool:
    if not glob:
        return True
    return fnmatch.fnmatchcase(rel, glob) or fnmatch.fnmatchcase(rel.rsplit("/", 1)[-1], glob)


# --------------------------------------------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------------------------------------------
class RepoTools:
    """``list_files`` / ``read_file`` / ``grep`` over one scanned project (read-only, redacted)."""

    def __init__(self, ctx: ScanContext, *, grep_time_budget: float = GREP_TIME_BUDGET_SECONDS):
        self.ctx = ctx
        self.grep_time_budget = grep_time_budget
        self._rel_files: List[Tuple[str, Any]] = sorted((ctx.rel_path(p), p) for p in ctx.files)
        self._lines_cache: Dict[Any, List[str]] = {}

    # -- helpers ----------------------------------------------------------------------------------------------
    def _redacted_lines(self, file_path: Any) -> Optional[List[str]]:
        cached = self._lines_cache.get(file_path)
        if cached is not None:
            return cached
        text = self.ctx.read_text(file_path)
        if text is None:
            return None
        lines = redact_secrets(text).splitlines()  # whole text first so multi-line secrets (PEM) are masked
        if len(self._lines_cache) >= _CACHE_FILES:
            self._lines_cache.pop(next(iter(self._lines_cache)))
        self._lines_cache[file_path] = lines
        return lines

    # -- list_files -------------------------------------------------------------------------------------------
    def list_files(self, args: Dict[str, Any]) -> str:
        prefix = _opt_str(args, "prefix")
        glob = _opt_str(args, "glob", 200)
        limit = _int_arg(args, "limit", 100, 1, MAX_LIST_LIMIT)
        prefix_clean = _clean_prefix(prefix) if prefix else ""
        matched = [rel for rel, _ in self._rel_files if rel.startswith(prefix_clean) and _glob_matches(rel, glob)]
        shown = matched[:limit]
        out = list(shown)
        if len(matched) > len(shown):
            out.append(f"... {len(matched) - len(shown)} more file(s) not shown (narrow prefix/glob or raise limit)")
        return "\n".join(out) if out else "(no matching files)"

    # -- read_file --------------------------------------------------------------------------------------------
    def read_file(self, args: Dict[str, Any]) -> str:
        file_path, error, rel = resolve_cited_path(self.ctx, args.get("path"))
        if file_path is None:
            raise ToolError(error or "file not found")
        lines = self._redacted_lines(file_path)
        if lines is None:
            raise ToolError("file not readable")
        total = len(lines)
        start = _int_arg(args, "start_line", 1, 1, max(1, total))
        end = _int_arg(args, "end_line", start + MAX_READ_LINES - 1, start, start + MAX_READ_LINES - 1)
        end = min(end, total, start + MAX_READ_LINES - 1)
        out: List[str] = []
        used = 0
        last = start - 1
        for n in range(start, end + 1):
            row = f"{n}: {lines[n - 1][:MAX_READ_LINE_CHARS]}"
            if used + len(row) + 1 > MAX_READ_CHARS:
                break
            out.append(row)
            used += len(row) + 1
            last = n
        header = f"{rel} (lines {start}-{last} of {total})"
        if last < min(total, start + MAX_READ_LINES - 1) and last < end:
            header += f" [output limited to {MAX_READ_CHARS // 1024} KB; continue at line {last + 1}]"
        elif last < total:
            header += f" [continue at line {last + 1}]"
        if not out:
            return f"{header}\n(empty range)"
        return header + "\n" + "\n".join(out)

    # -- grep -------------------------------------------------------------------------------------------------
    def grep(self, args: Dict[str, Any], deadline: Optional[float] = None) -> str:
        """Search redacted file content line by line. ``deadline`` is an absolute ``time.monotonic()`` value (from the
        agent's wall-clock budget); it is checked per file and per line."""
        pattern = args.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise ToolError("'pattern' must be a non-empty string")
        path_glob = _opt_str(args, "path_glob", 200)
        max_results = _int_arg(args, "max_results", 50, 1, MAX_GREP_RESULTS)
        try:
            compiled = compile_safe(pattern)  # re2 (linear time) or plain substring; never Python's `re`
        except PatternError as exc:
            raise ToolError(str(exc)) from None
        matches = compiled.search

        own = time.monotonic() + self.grep_time_budget
        deadline = own if deadline is None else min(own, deadline)
        results: List[str] = []
        skipped_large = 0
        stopped: Optional[str] = None
        for rel, file_path in self._rel_files:
            if not _glob_matches(rel, path_glob):
                continue
            if time.monotonic() > deadline:
                stopped = "time budget exhausted"
                break
            lines = self._redacted_lines(file_path)
            if lines is None:
                continue
            if sum(len(x) for x in lines) > MAX_GREP_FILE_CHARS:
                skipped_large += 1
                continue
            for n, line in enumerate(lines, start=1):
                if matches(line[:MAX_MATCH_LINE_CHARS]):
                    results.append(f"{rel}:{n}: {line[:MAX_GREP_LINE_CHARS]}")
                    if len(results) >= max_results:
                        stopped = f"limit of {max_results} results reached"
                        break
                if time.monotonic() > deadline:
                    stopped = "time budget exhausted"
                    break
            if stopped:
                break
        notes = []
        if stopped:
            notes.append(f"search stopped: {stopped}")
        if compiled.degraded:
            notes.append("regex syntax not interpreted: pattern searched as plain text (google-re2 not installed)")
        if skipped_large:
            notes.append(f"{skipped_large} file(s) over {MAX_GREP_FILE_CHARS // 1000} KB skipped")
        if not results:
            return "(no matches)" + (f" [{'; '.join(notes)}]" if notes else "")
        return "\n".join(results + ([f"[{'; '.join(notes)}]"] if notes else []))

    # -- specs ------------------------------------------------------------------------------------------------
    def specs(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                "list_files",
                "List project files (relative paths, sorted). Optional 'prefix' (directory prefix), 'glob' (fnmatch, e.g. '*.py') "
                f"and 'limit' (<= {MAX_LIST_LIMIT}).",
                {
                    "type": "object",
                    "properties": {
                        "prefix": {"type": "string"},
                        "glob": {"type": "string"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_LIMIT},
                    },
                },
                self.list_files,
            ),
            ToolSpec(
                "read_file",
                f"Read a project file with line numbers (max {MAX_READ_LINES} lines / {MAX_READ_CHARS // 1024} KB per call). "
                "'path' is project-relative. Secrets are masked.",
                {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "start_line": {"type": "integer", "minimum": 1},
                        "end_line": {"type": "integer", "minimum": 1},
                    },
                    "required": ["path"],
                },
                self.read_file,
            ),
            ToolSpec(
                "grep",
                f"Search project files line by line (case-insensitive). 'pattern' is a plain substring or a simple regex "
                f"(<= {MAX_PATTERN_CHARS} chars; RE2 syntax, linear time; nested quantifiers, alternation under a quantifier and back-references are rejected). Optional 'path_glob' "
                f"and 'max_results' (<= {MAX_GREP_RESULTS}). Output: path:line: text.",
                {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string"},
                        "path_glob": {"type": "string"},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_GREP_RESULTS},
                    },
                    "required": ["pattern"],
                },
                self.grep,
            ),
        ]


def build_repo_tools(ctx: ScanContext) -> List[ToolSpec]:
    """The read-only tool set (without ``submit_result``, which the agent loop adds)."""
    return RepoTools(ctx).specs()
