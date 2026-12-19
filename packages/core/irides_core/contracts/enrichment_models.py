"""Shared Pydantic v2 contracts for `irides-enrichment`."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from irides_core.contracts.discovery_models import ConfidenceLevel, Provenance

WikiLinkRelation = Literal[
    "fk",
    "pk_referenced_by",
    "implicit_fk",
    "uses_table",
    "used_by_project",
    "instance",
    "schema",
    "related",
]
RelationshipOrigin = Literal["explicit", "heuristic", "ai"]


class WikiLink(BaseModel):
    """Structured representation of a path-qualified Obsidian/OKF wikilink."""

    target: str
    alias: str
    relation: WikiLinkRelation
    source_column: Optional[str] = None
    target_column: Optional[str] = None
    confidence: ConfidenceLevel = "high"
    origin: RelationshipOrigin = "explicit"
    reason: Optional[str] = None
    provenance: Optional[Provenance] = None
    """Set only for agent-produced links (``ai-verified`` / ``ai-unverified``); ``None`` (omitted) = rule/legacy."""

    def to_wikilink(self) -> str:
        """Render as `[[target|alias]]`."""
        return f"[[{self.target}|{self.alias}]]"


class InferredRelationship(BaseModel):
    """Explicit, heuristic, or AI-deduced PK/FK relationship between catalog tables."""

    source_table_key: str
    source_column: str
    target_table_key: str
    target_column: str
    target_wikilink: str
    confidence: ConfidenceLevel = "medium"
    origin: RelationshipOrigin = "heuristic"
    reason: Optional[str] = None
    provenance: Optional[Provenance] = None
    """Set only for agent-produced relationships (``ai-verified`` / ``ai-unverified``); ``None`` (omitted) = rule/legacy."""


class EnrichmentMetadata(BaseModel):
    """Canonical enrichment payload attached to DB table or Prism JSON records."""

    enriched_at: str
    mode: Literal["static", "ai"] = "static"
    tldr: Optional[str] = None
    wikilinks: List[WikiLink] = Field(default_factory=list)
    explicit_relationships: List[InferredRelationship] = Field(default_factory=list)
    implicit_relationships: List[InferredRelationship] = Field(default_factory=list)
    used_by: List[Dict[str, Any]] = Field(default_factory=list)
    linked_tables: List[Dict[str, Any]] = Field(default_factory=list)
