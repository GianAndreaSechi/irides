"""Strict schema and limits of the curated override file (``irides.prism.yaml``)."""

from __future__ import annotations

from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from irides_core import DoubtKind

MAX_OVERRIDE_BYTES = 256 * 1024
MAX_NESTING_DEPTH = 20
"""Maximum nesting of mappings/lists accepted in an override file (real files use 4-5 levels). Deeper files are
refused instead of risking a ``RecursionError`` in the YAML loader or in the schema validation."""

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Usage = Literal["read", "write", "ddl", "unknown"]


class OverrideError(Exception):
    """The override file is unreadable or invalid (message is safe to show: it never echoes file content)."""


# --------------------------------------------------------------------------------------------------------------
class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InstanceAdd(_Strict):
    db_type: Short
    instance: Optional[Short] = None
    host: Optional[Short] = None
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    environment: Optional[Short] = None
    note: Optional[Text] = None


class InstanceMatch(_Strict):
    db_type: Short
    instance: Optional[Short] = None


class InstanceSetValues(_Strict):
    instance: Optional[Short] = None
    environment: Optional[Short] = None
    host: Optional[Short] = None


class InstanceSet(_Strict):
    match: InstanceMatch
    values: InstanceSetValues


class InstancesSection(_Strict):
    add: List[InstanceAdd] = Field(default_factory=list)
    remove: List[InstanceMatch] = Field(default_factory=list)
    set: List[InstanceSet] = Field(default_factory=list)


class TableAdd(_Strict):
    table: Short
    schema_name: Optional[Short] = None
    instance: Optional[Short] = None
    db_type: Short
    usage: List[Usage] = Field(default_factory=list)
    dynamic: bool = False
    note: Optional[Text] = None


class TableMatch(_Strict):
    table: Short
    schema_name: Optional[Short] = None


class TableSetValues(_Strict):
    db_type: Optional[Short] = None
    schema_name: Optional[Short] = None
    instance: Optional[Short] = None
    usage: Optional[List[Usage]] = None


class TableSet(_Strict):
    match: TableMatch
    values: TableSetValues


class TablesSection(_Strict):
    add: List[TableAdd] = Field(default_factory=list)
    remove: List[TableMatch] = Field(default_factory=list)
    set: List[TableSet] = Field(default_factory=list)


class DoubtResolve(_Strict):
    kind: Optional[DoubtKind] = None
    subject: Short
    resolution: Text


class DoubtsSection(_Strict):
    resolve: List[DoubtResolve] = Field(default_factory=list)


class DatabaseOverride(_Strict):
    summary: Optional[Text] = None
    instances: InstancesSection = Field(default_factory=InstancesSection)
    tables: TablesSection = Field(default_factory=TablesSection)
    doubts: DoubtsSection = Field(default_factory=DoubtsSection)


class TechnologyAdd(_Strict):
    canonical_id: Short
    name: Short
    category: Short
    purpose: Optional[Text] = None


class TechnologyOverride(_Strict):
    summary: Optional[Text] = None
    add: List[TechnologyAdd] = Field(default_factory=list)
    remove: List[Short] = Field(default_factory=list)


class OverrideFile(_Strict):
    version: Literal[1] = 1
    database: DatabaseOverride = Field(default_factory=DatabaseOverride)
    technology: TechnologyOverride = Field(default_factory=TechnologyOverride)


