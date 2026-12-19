"""Safe YAML loading of the override file with line tracking and nesting/size caps."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml
from pydantic import ValidationError

from .schema import MAX_NESTING_DEPTH, MAX_OVERRIDE_BYTES, OverrideError, OverrideFile

_MAX_ERRORS = 20
LineMap = Dict[Tuple[Any, ...], int]

# --------------------------------------------------------------------------------------------------------------
class _LDict(dict):
    """Mapping that remembers the 1-based line it started on."""

    line: int = 0


class _LineLoader(yaml.SafeLoader):
    """``SafeLoader`` (plain data only) that records mapping lines and refuses anchors/aliases (expansion bombs)."""

    def compose_node(self, parent: Any, index: Any) -> Any:  # type: ignore[override]
        if self.check_event(yaml.events.AliasEvent):
            raise OverrideError("YAML anchors/aliases are not allowed in the override file")
        return super().compose_node(parent, index)

    def construct_yaml_map(self, node: Any) -> Any:  # type: ignore[override]
        data = _LDict()
        data.line = node.start_mark.line + 1
        yield data
        data.update(self.construct_mapping(node))


_LineLoader.add_constructor("tag:yaml.org,2002:map", _LineLoader.construct_yaml_map)

LineMap = Dict[Tuple[Any, ...], int]


def _plain(obj: Any, path: Tuple[Any, ...], lines: LineMap, depth: int = 0) -> Any:
    if depth > MAX_NESTING_DEPTH:
        raise OverrideError(
            f"override file is nested too deeply (max {MAX_NESTING_DEPTH} levels)"
        )
    if isinstance(obj, dict):
        if isinstance(obj, _LDict):
            lines[path] = obj.line
        return {str(k): _plain(v, path + (str(k),), lines, depth + 1) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_plain(v, path + (i,), lines, depth + 1) for i, v in enumerate(obj)]
    return obj


def _format_loc(loc: Tuple[Any, ...]) -> str:
    out = ""
    for part in loc:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out or "<root>"


def _validation_message(exc: ValidationError) -> str:
    unknown: List[str] = []
    other: List[str] = []
    for err in exc.errors():
        loc = _format_loc(tuple(err.get("loc", ())))
        if err.get("type") == "extra_forbidden":
            unknown.append(loc)
        else:
            other.append(f"{loc}: {err.get('msg', 'invalid value')}")
    parts = []
    if unknown:
        parts.append("unknown key(s): " + ", ".join(unknown[:_MAX_ERRORS]))
    parts.extend(other[:_MAX_ERRORS])
    return "invalid override file: " + "; ".join(parts)


def load_override(path: Path, *, allow_symlink: bool = False) -> Tuple[OverrideFile, LineMap]:
    """Read, size-check, parse and validate an override file. Raises :class:`OverrideError` (never echoes content)."""
    try:
        if path.is_symlink() and not allow_symlink:
            raise OverrideError("override file is a symbolic link (refused)")
        if not path.is_file():
            raise OverrideError("override file not found or not a regular file")
        if path.stat().st_size > MAX_OVERRIDE_BYTES:
            raise OverrideError(f"override file is larger than {MAX_OVERRIDE_BYTES // 1024} KB")
        with path.open("rb") as fh:
            raw = fh.read(MAX_OVERRIDE_BYTES + 1)
    except OSError as exc:
        raise OverrideError(f"override file cannot be read ({type(exc).__name__})") from None
    if len(raw) > MAX_OVERRIDE_BYTES:
        raise OverrideError(f"override file is larger than {MAX_OVERRIDE_BYTES // 1024} KB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise OverrideError("override file is not valid UTF-8") from None
    try:
        loaded = yaml.load(text, Loader=_LineLoader)  # noqa: S506 - SafeLoader subclass: plain data only
    except OverrideError:
        raise
    except RecursionError:
        raise OverrideError(
            f"override file is nested too deeply (max {MAX_NESTING_DEPTH} levels)"
        ) from None
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        problem = getattr(exc, "problem", None) or "invalid YAML"
        raise OverrideError(f"YAML syntax error{where}: {str(problem)[:120]}") from None
    if loaded is None:
        loaded = _LDict()
    if not isinstance(loaded, dict):
        raise OverrideError("override file must contain a YAML mapping at the top level")
    lines: LineMap = {}
    try:
        data = _plain(loaded, (), lines)
        return OverrideFile.model_validate(data), lines
    except RecursionError:
        raise OverrideError(
            f"override file is nested too deeply (max {MAX_NESTING_DEPTH} levels)"
        ) from None
    except ValidationError as exc:
        raise OverrideError(_validation_message(exc)) from None


def find_override_file(root: Path) -> Optional[Path]:
    """``irides.prism.yaml`` (preferred) or ``.yml`` at ``root``; symlinks are returned (and refused when loading)."""
    for name in ("irides.prism.yaml", "irides.prism.yml"):
        candidate = root / name
        if candidate.is_symlink() or candidate.is_file():
            return candidate
    return None


