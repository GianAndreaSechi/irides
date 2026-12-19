"""Single source of truth for the AI result schema shared by the refiner and the agent.

Every field is declared once with (a) its hint in the prompt text shown to single-call / map-reduce refiners and (b) its
JSON-schema fragment used as the ``submit_result`` parameters of the agent. :func:`final_schema_prompt`,
:func:`facts_schema_prompt` and :func:`result_json_schema` are derived from these declarations.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, Tuple

_NULLABLE_STR: Dict[str, Any] = {"type": ["string", "null"]}
_STR: Dict[str, Any] = {"type": "string"}


@dataclass(frozen=True)
class Item:
    """An object inside a list: ``fields`` are ``(name, prompt hint, json schema)``; ``required`` is for the agent schema."""

    fields: Tuple[Tuple[str, Any, Dict[str, Any]], ...]
    required: Tuple[str, ...] = ()

    def prompt(self) -> Dict[str, Any]:
        return {name: hint for name, hint, _ in self.fields}

    def schema(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"type": "object", "properties": {name: sch for name, _, sch in self.fields}}
        if self.required:
            out["required"] = list(self.required)
        return out


def _citation(path_hint: str = "string", line_hint: str = "int", quote_hint: str = "string") -> Tuple[Tuple[str, Any, Dict[str, Any]], ...]:
    return (
        ("path", path_hint, {"type": "string", "description": "project-relative file path"}),
        ("line", line_hint, {"type": "integer", "description": "1-based line number"}),
        ("quote", quote_hint, {"type": "string", "description": "short verbatim quote (max 200 chars) from the cited line or +-2 lines"}),
    )


INSTANCE = Item(
    (
        ("db_type", "string", _STR),
        ("instance", "string|null", _NULLABLE_STR),
        ("host", "sanitized host|null", _NULLABLE_STR),
        ("port", "int|null", {"type": ["integer", "null"]}),
        *_citation(),
    ),
    ("db_type", "path", "line", "quote"),
)
TABLE = Item(
    (
        ("table", "string", _STR),
        ("schema_name", "string|null", _NULLABLE_STR),
        ("instance", "string|null", _NULLABLE_STR),
        ("db_type", "string|null", _NULLABLE_STR),
        ("usage", ["read|write|ddl|unknown"],
         {"type": "array", "items": {"type": "string", "enum": ["read", "write", "ddl", "unknown"]}}),
        *_citation(),
    ),
    ("table", "path", "line", "quote"),
)
TECHNOLOGY = Item(
    (
        ("canonical_id", "string", _STR),
        ("name", "string", _STR),
        ("category", "string", _STR),
        ("purpose", "string|null", _NULLABLE_STR),
        *_citation(),
    ),
    ("name", "category", "path", "line", "quote"),
)
REMOVE_TABLE = Item(
    (
        ("table", "name of a listed table that is clearly a false positive", _STR),
        ("reason", "short reason", _STR),
        *_citation("string|null", "int|null", "string|null"),
    ),
    ("table", "reason"),
)
REMOVE_TECHNOLOGY = Item(
    (
        ("canonical_id", "string", _STR),
        ("reason", "short reason", _STR),
        *_citation("string|null", "int|null", "string|null"),
    ),
    ("canonical_id", "reason"),
)
# agent-only items (hint ``None``: not part of the refiner prompt)
RESOLVED_DOUBT = Item(
    (("kind", None, _STR), ("subject", None, _STR), ("explanation", None, _STR), *_citation()),
    ("subject", "explanation", "path", "line", "quote"),
)
SUGGESTED_RULE = Item(
    (
        ("pattern", None, {"type": "string", "description": "simple regex (max 200 chars) matching the example quote"}),
        ("db_type", None, _NULLABLE_STR),
        ("technology", None, _NULLABLE_STR),
        *_citation(),
    ),
    ("pattern", "path", "line", "quote"),
)

#: Result keys in output order: ``(key, kind, definition, in_refiner_prompt)``. ``kind`` is ``text`` (definition =
#: ``(prompt hint, schema)``), ``list`` (definition = :class:`Item`) or ``map`` (definition = ``(prompt example, schema)``).
RESULT_KEYS: Tuple[Tuple[str, str, Any, bool], ...] = (
    ("database_summary", "text", ("1-2 sentences (string, optional)", _STR), True),
    ("technology_summary", "text", ("1-2 sentences (string, optional)", _STR), True),
    ("additional_instances", "list", INSTANCE, True),
    ("additional_tables", "list", TABLE, True),
    ("additional_technologies", "list", TECHNOLOGY, True),
    ("remove_tables", "list", REMOVE_TABLE, True),
    ("remove_technologies", "list", REMOVE_TECHNOLOGY, True),
    ("technology_purposes", "map",
     ({"canonical_id": "improved concise purpose"}, {"type": "object", "additionalProperties": {"type": "string"}}), True),
    ("resolved_doubts", "list", RESOLVED_DOUBT, False),
    ("suggested_rules", "list", SUGGESTED_RULE, False),
)

#: Per-module facts of the map-reduce strategy: ``(facts key, definition)``.
FACTS_KEYS: Tuple[Tuple[str, Item], ...] = (("instances", INSTANCE), ("tables", TABLE), ("technologies", TECHNOLOGY))


def _render(entries: "list[tuple[str, Any]]") -> str:
    body = ",\n".join(f"  {json.dumps(key)}: {json.dumps(value, ensure_ascii=False)}" for key, value in entries)
    return "{\n" + body + "\n}"


def final_schema_prompt() -> str:
    """Prompt text of the refiner's final result schema (single call and map-reduce merge)."""
    entries = []
    for key, kind, definition, in_prompt in RESULT_KEYS:
        if not in_prompt:
            continue
        entries.append((key, [definition.prompt()] if kind == "list" else definition[0]))
    return _render(entries)


def facts_schema_prompt() -> str:
    """Prompt text of the per-module facts schema of the map-reduce strategy."""
    return _render([(key, [item.prompt()]) for key, item in FACTS_KEYS])


def result_json_schema() -> Dict[str, Any]:
    """JSON schema of the agent's ``submit_result`` arguments (refiner fields plus resolved doubts / suggested rules)."""
    props: Dict[str, Any] = {}
    for key, kind, definition, _ in RESULT_KEYS:
        if kind == "list":
            props[key] = {"type": "array", "items": definition.schema()}
        else:
            props[key] = definition[1]
    return {"type": "object", "properties": props}


