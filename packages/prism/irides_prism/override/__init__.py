"""Curated override file (``irides.prism.yaml``): the highest-priority input, applied after static scan, AI and agent.

The file is *data*, never code: it is read with a YAML loader that only builds plain dicts/lists/scalars (no tags, no
anchors/aliases), is capped in size, validated against a strict schema (unknown keys are errors) and symlinks are refused
(a scanned repository must not be able to point it at another file). Values are rendered through the normal, escaping
renderer; free text and hosts are passed through ``redact_secrets`` / ``sanitize_connection_uri`` anyway.

Application is deterministic. Order inside each section: ``remove`` -> ``set`` -> ``add``. Added/changed entries get
``provenance: override``, ``confidence: high`` and an evidence ``{path: <file name>, line: <line in the file>, detail:
override}``. An invalid file never fails the run: the project keeps its generated documents and the error is reported.
"""

from .apply import apply_override, resolve_override_path
from .loader import LineMap, find_override_file, load_override
from .schema import (
    MAX_NESTING_DEPTH,
    MAX_OVERRIDE_BYTES,
    OverrideError,
    OverrideFile,
)

__all__ = [
    "LineMap",
    "MAX_NESTING_DEPTH",
    "MAX_OVERRIDE_BYTES",
    "OverrideError",
    "OverrideFile",
    "apply_override",
    "find_override_file",
    "load_override",
    "resolve_override_path",
]
