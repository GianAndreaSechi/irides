"""Shared Pydantic models and ownership helpers for repository discovery docs."""

from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field

from .exporting.artifact_store import extract_frontmatter


ConfidenceLevel = Literal["high", "medium", "low"]
TableUsageType = Literal["read", "write", "ddl", "unknown"]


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
    evidence: List[DocEvidence] = Field(default_factory=list)


class DatabaseTableEntry(BaseModel):
    """Normalized description of a table or collection referenced by a project."""

    table: str
    schema_name: Optional[str] = None
    instance: Optional[str] = None
    db_type: Optional[str] = None
    usage: List[TableUsageType] = Field(default_factory=list)
    confidence: ConfidenceLevel = "medium"
    evidence: List[DocEvidence] = Field(default_factory=list)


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


class TechnologyEntry(BaseModel):
    """Normalized description of a prominent technology or platform used by a project."""

    canonical_id: str
    name: str
    category: str
    version: Optional[str] = None
    purpose: Optional[str] = None
    confidence: ConfidenceLevel = "medium"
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
