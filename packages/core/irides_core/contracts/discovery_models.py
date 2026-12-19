"""Shared Pydantic models and ownership helpers for repository discovery docs."""

from __future__ import annotations

from typing import Any, List, Literal, Optional
from pydantic import BaseModel, Field, model_serializer

from .exporting.artifact_store import extract_frontmatter


ConfidenceLevel = Literal["high", "medium", "low"]
TableUsageType = Literal["read", "write", "ddl", "unknown"]
DoubtKind = Literal[
    "dependency_only_instance",
    "low_confidence_instance",
    "inferred_db_type",
    "fixture_only_table",
    "dynamic_table",
    "unparsed_sql",
    "system_catalog_access",
    "php_no_connection",
    "orm_no_tables",
    "ai_unverified",
    "ai_suggested_removal",
]
Provenance = Literal["rule", "ai-verified", "ai-unverified", "override"]
"""Where an entry comes from: deterministic rule (default), AI + verified citation, AI without verification, manual override."""


class DocEvidence(BaseModel):
    """Reference to the file/symbol/line where a database or technology was observed."""

    path: str
    line: Optional[int] = None
    symbol: Optional[str] = None
    detail: Optional[str] = None


class DatabaseInstanceEntry(BaseModel):
    """Normalized description of a database engine, instance, and sanitized host."""

    db_type: str
    instance: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    environment: Optional[str] = None
    confidence: ConfidenceLevel = "medium"
    dependency_only: bool = False
    """True when the instance is only backed by dependency manifests / technology stack (no concrete usage)."""
    provenance: Provenance = "rule"
    evidence: List[DocEvidence] = Field(default_factory=list)


class DatabaseTableEntry(BaseModel):
    """Normalized description of a table or collection referenced by a project."""

    table: str
    schema_name: Optional[str] = None
    instance: Optional[str] = None
    db_type: Optional[str] = None
    usage: List[TableUsageType] = Field(default_factory=list)
    confidence: ConfidenceLevel = "medium"
    from_fixtures: bool = False
    """True when ALL evidence comes from tests/fixtures/examples paths."""
    dynamic: bool = False
    """True when the table name is a template (e.g. ``orders_{context}``) kept literally."""
    provenance: Provenance = "rule"
    evidence: List[DocEvidence] = Field(default_factory=list)


class DoubtEntry(BaseModel):
    """Something the static scan could not establish with confidence and that should be verified."""

    kind: DoubtKind
    subject: str
    reason: str
    evidence: List[DocEvidence] = Field(default_factory=list)
    resolved: bool = False
    """True when an agent resolved the doubt with a verified citation (the doubt is kept, never deleted)."""
    resolution: Optional[str] = None
    """Short explanation of the resolution (only set when ``resolved``)."""

    @model_serializer(mode="wrap")
    def _omit_unresolved_fields(self, handler: Any) -> Any:
        """Keep documents without resolutions byte-identical to the pre-``resolved`` schema."""
        data = handler(self)
        if isinstance(data, dict) and not data.get("resolved"):
            data.pop("resolved", None)
            data.pop("resolution", None)
        return data


class DatabaseOverviewDoc(BaseModel):
    """Canonical representation of an Irides-managed `database.md` document."""

    managed_by: str = "irides"
    generated_by: str = "irides-prism"
    doc_type: Literal["database"] = "database"
    schema_version: str = "1"
    project: str
    repository: Optional[str] = None
    project_path: Optional[str] = None
    mode: Literal["static", "ai"] = "static"
    summary: Optional[str] = None
    instances: List[DatabaseInstanceEntry] = Field(default_factory=list)
    tables: List[DatabaseTableEntry] = Field(default_factory=list)
    doubts: List[DoubtEntry] = Field(default_factory=list)


class TechnologyEntry(BaseModel):
    """Normalized description of a prominent technology or platform used by a project."""

    canonical_id: str
    name: str
    category: str
    version: Optional[str] = None
    purpose: Optional[str] = None
    confidence: ConfidenceLevel = "medium"
    provenance: Provenance = "rule"
    evidence: List[DocEvidence] = Field(default_factory=list)


class TechnologyOverviewDoc(BaseModel):
    """Canonical representation of an Irides-managed `technology.md` document."""

    managed_by: str = "irides"
    generated_by: str = "irides-prism"
    doc_type: Literal["technology"] = "technology"
    schema_version: str = "1"
    project: str
    repository: Optional[str] = None
    project_path: Optional[str] = None
    mode: Literal["static", "ai"] = "static"
    summary: Optional[str] = None
    technologies: List[TechnologyEntry] = Field(default_factory=list)


def is_irides_managed_markdown(content: str) -> bool:
    """Return True if Markdown content has YAML frontmatter explicitly managed by Irides."""
    frontmatter = extract_frontmatter(content)
    if not isinstance(frontmatter, dict):
        return False
    return frontmatter.get("managed_by") == "irides"
